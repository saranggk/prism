"""Research runs: start, follow, cancel, and save a validated agent draft."""

import logging
import time
from datetime import datetime
from typing import Any, Literal
from uuid import UUID, uuid4

import anthropic
from fastapi import APIRouter, HTTPException
from pgqueuer.db import SyncPsycopgDriver
from pgqueuer.queries import SyncQueries
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from prism.agent_tools import _ready_scope
from prism.collections import Collection, _collection, _range, _title
from prism.config import get_settings
from prism.jobs import connect
from prism.research_agent import Cancelled, ResearchAgent, RunFailed, load_scope

logger = logging.getLogger(__name__)
router = APIRouter()
ENTRYPOINT = "research_run"
MISSING_CREDENTIALS = (
    "The worker has no valid Anthropic credentials. Set ANTHROPIC_API_KEY (or run "
    "`ant auth login`) for the worker, restart it, and start a new run."
)


class NewRun(BaseModel):
    question: str = Field(max_length=500)
    video_ids: list[UUID] = Field(max_length=20)


class RunStep(BaseModel):
    kind: Literal["search", "inspect", "check"]
    label: str
    detail: str


class DraftSource(BaseModel):
    kind: Literal["segment", "frame"]
    ordinal: int
    start_seconds: float
    end_seconds: float
    text: str | None
    frame_url: str | None


class DraftItem(BaseModel):
    video_id: UUID
    video_title: str
    start_seconds: float
    end_seconds: float
    reason: str
    evidence: list[Literal["frame", "transcript"]]
    sources: list[DraftSource]
    playback_url: str


class RunUsage(BaseModel):
    model_turns: int = 0
    searches: int = 0
    inspections: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    estimated_cost_usd: float | None = 0.0
    rejected_items: int = 0
    models: list[str] = []
    duration_seconds: float | None = None


class ResearchRun(BaseModel):
    id: UUID
    question: str
    video_ids: list[UUID]
    status: Literal[
        "queued", "running", "completed", "insufficient_evidence", "failed", "cancelled"
    ]
    model: str
    steps: list[RunStep]
    summary: str | None
    items: list[DraftItem]
    usage: RunUsage
    error: str | None
    collection_id: UUID | None
    created_at: datetime
    updated_at: datetime


class SaveItem(BaseModel):
    video_id: UUID
    start_seconds: float
    end_seconds: float
    note: str = Field(default="", max_length=500)


class SaveDraft(BaseModel):
    title: str = Field(max_length=100)
    items: list[SaveItem] = Field(min_length=1, max_length=5)


def _model(row: dict[str, Any]) -> ResearchRun:
    items = []
    for item in row["items"]:
        video_id = item["video_id"]
        sources = [
            DraftSource(
                **source,
                frame_url=f"/videos/{video_id}/frames/{source['ordinal']}"
                if source["kind"] == "frame"
                else None,
            )
            for source in item["sources"]
        ]
        items.append(DraftItem(
            **{key: value for key, value in item.items() if key != "sources"},
            sources=sources,
            playback_url=f"/videos/{video_id}/media",
        ))
    return ResearchRun(
        **{key: row[key] for key in ResearchRun.model_fields if key not in ("items", "usage")},
        items=items,
        usage=RunUsage(**row["usage"]),
    )


def _get(db, run_id: UUID, *, lock: bool = False) -> dict[str, Any]:
    suffix = " FOR UPDATE" if lock else ""
    row = db.execute(f"SELECT * FROM research_runs WHERE id = %s{suffix}", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Research run not found.")
    return row


def _claim_demo_run(db, daily_limit: int) -> None:
    """Refuse a run once the hosted demo has used today's (UTC) runs.

    The transaction-scoped lock serializes concurrent starts, so the count cannot be
    read twice before either new run is inserted.
    """
    db.execute("SELECT pg_advisory_xact_lock(hashtext('prism-demo-research-runs'))")
    started_today = db.execute(
        "SELECT count(*) AS started FROM research_runs "
        "WHERE created_at >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"
    ).fetchone()["started"]
    if started_today >= daily_limit:
        raise HTTPException(
            status_code=429,
            detail="Today's demo research runs are used up. Please try again tomorrow.",
        )


@router.post("/research-runs", response_model=ResearchRun, status_code=201)
def start_run(value: NewRun) -> ResearchRun:
    question = " ".join(value.question.split())
    if not question:
        raise HTTPException(status_code=422, detail="Enter a research question.")
    try:
        scope = _ready_scope(value.video_ids)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    run_id = uuid4()
    settings = get_settings()
    with connect() as db, db.transaction():
        if settings.demo_mode:
            _claim_demo_run(db, settings.demo_daily_research_runs)
        db.execute(
            "INSERT INTO research_runs (id, question, video_ids, model) VALUES (%s, %s, %s, %s)",
            (run_id, question, scope.video_ids, settings.agent_model),
        )
        SyncQueries(SyncPsycopgDriver(db)).enqueue(ENTRYPOINT, str(run_id).encode())
        return _model(_get(db, run_id))


@router.get("/research-runs/{run_id}", response_model=ResearchRun)
def get_run(run_id: UUID) -> ResearchRun:
    with connect() as db:
        return _model(_get(db, run_id))


@router.post("/research-runs/{run_id}/cancel", response_model=ResearchRun)
def cancel_run(run_id: UUID) -> ResearchRun:
    with connect() as db, db.transaction():
        row = _get(db, run_id, lock=True)
        if row["status"] == "queued":
            db.execute(
                "UPDATE research_runs SET status = 'cancelled', cancel_requested = true, "
                "finished_at = now(), updated_at = now() WHERE id = %s",
                (run_id,),
            )
        elif row["status"] == "running":
            db.execute(
                "UPDATE research_runs SET cancel_requested = true, updated_at = now() "
                "WHERE id = %s",
                (run_id,),
            )
        else:
            raise HTTPException(status_code=409, detail="This run has already finished.")
        return _model(_get(db, run_id))


@router.post("/research-runs/{run_id}/collection", response_model=Collection, status_code=201)
def save_draft(run_id: UUID, value: SaveDraft) -> Collection:
    """Create one collection from the reviewed draft, all items or none."""
    collection_id = uuid4()
    with connect() as db, db.transaction():
        run = _get(db, run_id, lock=True)
        if run["status"] != "completed":
            raise HTTPException(status_code=409, detail="Only a completed draft can be saved.")
        scope = set(run["video_ids"])
        if any(item.video_id not in scope for item in value.items):
            raise HTTPException(
                status_code=422, detail="Draft items must come from the run's selected videos."
            )
        db.execute(
            "INSERT INTO collections (id, title) VALUES (%s, %s)",
            (collection_id, _title(value.title)),
        )
        for position, item in enumerate(value.items):
            _range(db, item.video_id, item.start_seconds, item.end_seconds)
            db.execute(
                "INSERT INTO collection_items (id, collection_id, video_id, start_seconds, "
                "end_seconds, note, position) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (uuid4(), collection_id, item.video_id, item.start_seconds, item.end_seconds,
                 item.note.strip(), position),
            )
        db.execute(
            "UPDATE research_runs SET collection_id = %s, updated_at = now() WHERE id = %s",
            (collection_id, run_id),
        )
        return _collection(db, collection_id)


class DatabaseRecorder:
    """Persists visible progress so a refreshed page can follow the run."""

    def __init__(self, run_id: UUID) -> None:
        self.run_id = run_id

    def step(self, kind: str, label: str, detail: str) -> None:
        with connect() as db:
            db.execute(
                "UPDATE research_runs SET steps = steps || %s, updated_at = now() WHERE id = %s",
                (Jsonb([{"kind": kind, "label": label, "detail": detail}]), self.run_id),
            )

    def usage(self, usage: dict[str, Any]) -> None:
        with connect() as db:
            db.execute(
                "UPDATE research_runs SET usage = %s, updated_at = now() WHERE id = %s",
                (Jsonb(usage), self.run_id),
            )

    def cancel_requested(self) -> bool:
        with connect() as db:
            row = db.execute(
                "SELECT cancel_requested FROM research_runs WHERE id = %s", (self.run_id,)
            ).fetchone()
        return row is None or row["cancel_requested"]


def _finish(run_id: UUID, status: str, *, started: float, summary: str | None = None,
            items: list[dict[str, Any]] | None = None, error: str | None = None) -> None:
    with connect() as db, db.transaction():
        db.execute(
            "UPDATE research_runs SET status = %s, summary = %s, items = %s, error = %s, "
            "usage = usage || %s, finished_at = now(), updated_at = now() "
            "WHERE id = %s AND status = 'running'",
            (status, summary, Jsonb(items or []), error,
             Jsonb({"duration_seconds": round(time.monotonic() - started, 2)}), run_id),
        )


def execute_run(run_id: UUID, client: Any = None) -> None:
    """Worker entry point: claim a queued run and drive it to a terminal state."""
    with connect() as db, db.transaction():
        row = db.execute(
            "UPDATE research_runs SET status = 'running', started_at = now(), updated_at = now() "
            "WHERE id = %s AND status = 'queued' AND NOT cancel_requested "
            "RETURNING question, video_ids, model",
            (run_id,),
        ).fetchone()
    if row is None:
        return
    started = time.monotonic()
    try:
        agent = ResearchAgent(
            client or anthropic.Anthropic(timeout=90.0, max_retries=2),
            model=row["model"],
            effort=get_settings().agent_effort,
            question=row["question"],
            scope=load_scope(row["video_ids"]),
            recorder=DatabaseRecorder(run_id),
        )
        outcome = agent.run()
        _finish(run_id, outcome.status, started=started, summary=outcome.summary,
                items=outcome.items)
    except Cancelled:
        _finish(run_id, "cancelled", started=started)
    except RunFailed as exc:
        _finish(run_id, "failed", started=started, error=str(exc))
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        _finish(run_id, "failed", started=started, error=MISSING_CREDENTIALS)
    except anthropic.APIStatusError as exc:
        _finish(run_id, "failed", started=started,
                error=f"The model service returned an error ({exc.status_code}). Try again.")
    except anthropic.APIConnectionError:
        _finish(run_id, "failed", started=started,
                error="Could not reach the model service. Check the connection and try again.")
    except anthropic.AnthropicError as exc:
        logger.exception("Research run %s could not call the model", run_id)
        _finish(run_id, "failed", started=started, error=f"Model setup failed: {str(exc)[:300]}")
    except TypeError as exc:
        # The SDK raises TypeError when it finds no API key, token, or profile at all.
        if "authentication method" not in str(exc):
            logger.exception("Research run %s failed", run_id)
            _finish(run_id, "failed", started=started,
                    error="The research run failed unexpectedly. Start a new run.")
            return
        _finish(run_id, "failed", started=started, error=MISSING_CREDENTIALS)
    except Exception:
        logger.exception("Research run %s failed", run_id)
        _finish(run_id, "failed", started=started,
                error="The research run failed unexpectedly. Start a new run.")


def reconcile_interrupted_runs() -> None:
    """A run left 'running' by a stopped worker cannot resume its model conversation."""
    with connect() as db:
        db.execute(
            "UPDATE research_runs SET status = 'failed', finished_at = now(), updated_at = now(), "
            "error = 'The worker stopped during this run. Start a new run.' "
            "WHERE status = 'running'"
        )
