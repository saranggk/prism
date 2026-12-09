"""A bounded tool loop that proposes source-backed moments or abstains.

The model only reads: it can search the selected videos, inspect original transcript
segments and sampled frames, and submit a draft. Every draft item is checked here,
deterministically, against the records the model actually inspected.
"""

import base64
import json
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from uuid import UUID

from fastapi import HTTPException

from prism.agent_tools import inspect_moment, search_moments
from prism.jobs import connect
from prism.playback import _registered_file

MAX_SEARCHES = 4
MAX_INSPECTIONS = 8
MAX_ITEMS = 5
MAX_TURNS = 12
TIME_LIMIT_SECONDS = 240
MAX_FRAMES_PER_INSPECTION = 3
MAX_RANGE_SECONDS = 180
RANGE_TOLERANCE_SECONDS = 2.5
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# USD per million tokens: input, output, cache read, 5-minute cache write.
PRICES = {"claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50)}

SYSTEM = """You are Prism's research assistant. A user asks a question about a set of selected \
videos, usually software tutorials and product demos. Find up to five moments that answer the \
question, each backed by source evidence you inspected, or report that the evidence is \
insufficient.

How to work:
- search_moments returns candidate moments. Candidates are leads, not evidence: a search \
excerpt, a video title, or a nearby context frame cannot support a claim on its own.
- Before proposing a moment, call inspect_moment near it. It returns the original transcript \
segments and up to three sampled frames as images, each identified by kind and ordinal.
- When results are weak, rephrase the query or change the search mode. Use transcript mode \
for things that are said, visual mode for things that appear on screen, and combined when \
unsure. Frames are sampled about every five seconds and show still views, not motion.
- Finish by calling submit_draft. For each item, give a tight time range around the \
supporting evidence, a one-sentence reason stating what the evidence shows, and the \
inspected sources that support it. Cite only sources that inspect_moment returned for that \
video, inside or right next to the range.
- If nothing you inspected directly answers the question, submit outcome \
insufficient_evidence with no items. Proposing an unsupported moment is worse than proposing \
none.

Limits for one run: 4 searches, 8 inspections, 12 model turns. Tool results report what \
remains."""

_SOURCE_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": ["segment", "frame"]},
        "ordinal": {"type": "integer"},
    },
    "required": ["kind", "ordinal"],
    "additionalProperties": False,
}
TOOLS = [
    {
        "name": "search_moments",
        "description": (
            "Search the selected videos for candidate moments. Returns up to 8 candidates "
            "with a time range, the evidence type that matched, and a transcript excerpt when "
            "one matched. Candidates must be inspected before they are proposed."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search phrase, 1-300 characters."},
                "mode": {
                    "type": "string",
                    "enum": ["combined", "transcript", "visual"],
                    "description": "transcript: spoken words; visual: what is on screen; "
                    "combined: both.",
                },
            },
            "required": ["query", "mode"],
            "additionalProperties": False,
        },
    },
    {
        "name": "inspect_moment",
        "description": (
            "Read the original transcript segments within 15 seconds of a time in one "
            "selected video, and see up to three sampled frames nearest that time. Each "
            "segment and shown frame has an ordinal you can cite in submit_draft."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "video_id": {"type": "string", "description": "A selected video's ID."},
                "time_seconds": {"type": "number", "description": "Time to inspect."},
            },
            "required": ["video_id", "time_seconds"],
            "additionalProperties": False,
        },
    },
    {
        "name": "submit_draft",
        "description": (
            "Finish the run. Submit up to five source-backed moments as a draft for the user "
            "to review, or outcome insufficient_evidence with an empty items list."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "outcome": {"type": "string", "enum": ["draft", "insufficient_evidence"]},
                "summary": {
                    "type": "string",
                    "description": "One or two sentences for the user about what was found.",
                },
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "video_id": {"type": "string"},
                            "start_seconds": {"type": "number"},
                            "end_seconds": {"type": "number"},
                            "reason": {"type": "string"},
                            "sources": {"type": "array", "items": _SOURCE_SCHEMA},
                        },
                        "required": [
                            "video_id", "start_seconds", "end_seconds", "reason", "sources"
                        ],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["outcome", "summary", "items"],
            "additionalProperties": False,
        },
    },
]


class Cancelled(Exception):
    """The user asked to stop the run."""


class RunFailed(Exception):
    """The run ended without a result; the message is shown to the user."""


class Recorder(Protocol):
    def step(self, kind: str, label: str, detail: str) -> None: ...
    def usage(self, usage: dict[str, Any]) -> None: ...
    def cancel_requested(self) -> bool: ...


@dataclass
class Outcome:
    status: Literal["completed", "insufficient_evidence"]
    summary: str
    items: list[dict[str, Any]]


@dataclass
class Usage:
    model_turns: int = 0
    searches: int = 0
    inspections: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    estimated_cost_usd: float | None = 0.0
    rejected_items: int = 0
    models: list[str] = field(default_factory=list)

    def add(self, response: Any) -> None:
        usage = response.usage
        counts = (
            usage.input_tokens or 0,
            usage.output_tokens or 0,
            getattr(usage, "cache_read_input_tokens", 0) or 0,
            getattr(usage, "cache_creation_input_tokens", 0) or 0,
        )
        self.model_turns += 1
        self.input_tokens += counts[0]
        self.output_tokens += counts[1]
        self.cache_read_input_tokens += counts[2]
        self.cache_creation_input_tokens += counts[3]
        if response.model not in self.models:
            self.models.append(response.model)
        prices = PRICES.get(response.model)
        if prices is None or self.estimated_cost_usd is None:
            self.estimated_cost_usd = None
        else:
            turn = sum(count * price for count, price in zip(counts, prices, strict=True))
            self.estimated_cost_usd = round(self.estimated_cost_usd + turn / 1_000_000, 6)

    def as_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


def load_scope(video_ids: list[UUID]) -> dict[UUID, dict[str, Any]]:
    with connect() as db:
        rows = db.execute(
            "SELECT id, title, duration_seconds, transcript_state, visual_state FROM videos "
            "WHERE status = 'ready' AND id = ANY(%s)",
            (video_ids,),
        ).fetchall()
    if len(rows) != len(set(video_ids)):
        raise RunFailed("A selected video is no longer ready. Start a new run.")
    by_id = {row["id"]: row for row in rows}
    return {video_id: by_id[video_id] for video_id in dict.fromkeys(video_ids)}


def _frame_image(video_id: UUID, ordinal: int) -> str | None:
    with connect() as db:
        row = db.execute(
            "SELECT path FROM frames WHERE video_id = %s AND ordinal = %s", (video_id, ordinal)
        ).fetchone()
    if row is None:
        return None
    try:
        return base64.standard_b64encode(_registered_file(row["path"]).read_bytes()).decode()
    except HTTPException:
        return None


def _error_text(exc: Exception) -> str:
    if isinstance(exc, HTTPException):
        return str(exc.detail)
    return str(exc)


class ResearchAgent:
    def __init__(
        self,
        client: Any,
        *,
        model: str,
        effort: str,
        question: str,
        scope: dict[UUID, dict[str, Any]],
        recorder: Recorder,
        clock: Callable[[], float] = time.monotonic,
        frame_image: Callable[[UUID, int], str | None] = _frame_image,
    ) -> None:
        self.client = client
        self.model = model
        self.effort = effort
        self.question = question
        self.scope = scope
        self.recorder = recorder
        self.clock = clock
        self.frame_image = frame_image
        self.started = clock()
        self.usage = Usage()
        self.corrected = False
        # Only records shown to the model can be cited: (video, ordinal) -> source.
        self.segments: dict[tuple[UUID, int], dict[str, Any]] = {}
        self.frames: dict[tuple[UUID, int], dict[str, Any]] = {}

    def run(self) -> Outcome:
        messages: list[dict[str, Any]] = [{"role": "user", "content": self._brief()}]
        while True:
            self._check_limits()
            response = self._call(messages)
            messages.append({"role": "assistant", "content": response.content})
            uses = [block for block in response.content if block.type == "tool_use"]
            if not uses:
                messages.append({"role": "user", "content": "Finish by calling submit_draft."})
                continue
            results: list[dict[str, Any]] = []
            outcome = None
            for block in uses:
                content, is_error, finished = self._dispatch(block.name, block.input)
                result = {"type": "tool_result", "tool_use_id": block.id, "content": content}
                if is_error:
                    result["is_error"] = True
                results.append(result)
                outcome = outcome or finished
            if outcome is not None:
                return outcome
            if self.usage.model_turns == MAX_TURNS - 1:
                results.append(
                    {"type": "text", "text": "One model turn remains. Call submit_draft now."}
                )
            messages.append({"role": "user", "content": results})

    def _brief(self) -> str:
        lines = [f"Question: {self.question}", "", "Selected videos:"]
        for video_id, video in self.scope.items():
            transcript = "yes" if video["transcript_state"] == "present" else "no"
            frames = "yes" if video["visual_state"] == "ready" else "no"
            lines.append(
                f"- {video_id}: {video['title']} ({video['duration_seconds']:.0f} s; "
                f"transcript: {transcript}; searchable frames: {frames})"
            )
        return "\n".join(lines)

    def _check_limits(self) -> None:
        if self.recorder.cancel_requested():
            raise Cancelled
        if self.clock() - self.started > TIME_LIMIT_SECONDS:
            raise RunFailed(
                f"The run reached its {TIME_LIMIT_SECONDS}-second limit before finishing."
            )
        if self.usage.model_turns >= MAX_TURNS:
            raise RunFailed(f"The run reached its {MAX_TURNS}-turn limit before finishing.")

    def _call(self, messages: list[dict[str, Any]]) -> Any:
        response = self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            system=SYSTEM,
            tools=TOOLS,
            messages=messages,
            thinking={"type": "adaptive"},
            output_config={"effort": self.effort},
            cache_control={"type": "ephemeral"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
        self.usage.add(response)
        self.recorder.usage(self.usage.as_dict())
        if response.stop_reason == "refusal":
            raise RunFailed("The model declined to research this question.")
        if response.stop_reason == "max_tokens":
            raise RunFailed("The model response was cut off. Start a new run.")
        return response

    def _dispatch(self, name: str, tool_input: Any) -> tuple[Any, bool, Outcome | None]:
        if self.recorder.cancel_requested():
            raise Cancelled
        if not isinstance(tool_input, dict):
            return "Tool input must be an object.", True, None
        if name == "search_moments":
            return (*self._search(tool_input), None)
        if name == "inspect_moment":
            return (*self._inspect(tool_input), None)
        if name == "submit_draft":
            return self._submit(tool_input)
        return f"Unknown tool {name}.", True, None

    def _search(self, tool_input: dict[str, Any]) -> tuple[str, bool]:
        if self.usage.searches >= MAX_SEARCHES:
            return "Search limit reached. Inspect candidates or call submit_draft.", True
        query = str(tool_input.get("query", "")).strip()
        mode = tool_input.get("mode")
        if not 1 <= len(query) <= 300 or mode not in ("combined", "transcript", "visual"):
            return "Give a 1-300 character query and a supported mode.", True
        self.usage.searches += 1
        try:
            found = search_moments(query, list(self.scope), mode=mode)
        except (ValueError, HTTPException) as exc:
            return f"Search failed: {_error_text(exc)}", True
        candidates = [
            {
                "video_id": str(moment.video_id),
                "video_title": moment.video_title,
                "start_seconds": round(moment.start_seconds, 2),
                "end_seconds": round(moment.end_seconds, 2),
                "matched": moment.evidence,
                "excerpt": (moment.excerpt or "")[:280] or None,
            }
            for moment in found.moments[:8]
        ]
        label = {"combined": "all evidence", "transcript": "transcripts", "visual": "frames"}
        self.recorder.step(
            "search",
            f"Searched {label[mode]} for “{query}”",
            f"{len(candidates)} candidate{'s' if len(candidates) != 1 else ''}",
        )
        return json.dumps({
            "state": found.state,
            "candidates": candidates,
            "unsearchable_video_ids": [str(video) for video in found.unsearchable_video_ids],
            "searches_remaining": MAX_SEARCHES - self.usage.searches,
        }), False

    def _inspect(self, tool_input: dict[str, Any]) -> tuple[Any, bool]:
        if self.usage.inspections >= MAX_INSPECTIONS:
            return "Inspection limit reached. Call submit_draft.", True
        try:
            video_id = UUID(str(tool_input.get("video_id")))
            time_seconds = float(tool_input.get("time_seconds"))
        except (TypeError, ValueError):
            return "Give a selected video ID and a time in seconds.", True
        if video_id not in self.scope:
            return "That video is not one of the selected videos.", True
        if not math.isfinite(time_seconds):
            return "Give a finite time in seconds.", True
        self.usage.inspections += 1
        try:
            window = inspect_moment(video_id, time_seconds, list(self.scope))
        except (ValueError, HTTPException) as exc:
            return f"Inspection failed: {_error_text(exc)}", True
        segments = []
        for segment in window.segments:
            source = {
                "kind": "segment",
                "ordinal": segment.ordinal,
                "start_seconds": segment.start_seconds,
                "end_seconds": segment.end_seconds,
                "text": segment.text,
            }
            self.segments[(video_id, segment.ordinal)] = source
            segments.append({key: source[key] for key in source if key != "kind"})
        nearest = sorted(
            (frame for frame in window.frames if frame.media_available),
            key=lambda frame: (abs(frame.time_seconds - time_seconds), frame.ordinal),
        )[:MAX_FRAMES_PER_INSPECTION]
        images: list[dict[str, Any]] = []
        shown = []
        for frame in sorted(nearest, key=lambda frame: frame.time_seconds):
            data = self.frame_image(video_id, frame.ordinal)
            if data is None:
                continue
            self.frames[(video_id, frame.ordinal)] = {
                "kind": "frame",
                "ordinal": frame.ordinal,
                "start_seconds": frame.time_seconds,
                "end_seconds": frame.time_seconds,
                "text": None,
            }
            shown.append({"ordinal": frame.ordinal, "time_seconds": frame.time_seconds})
            images.append({"type": "text", "text": f"Frame {frame.ordinal} at "
                           f"{frame.time_seconds:.1f} s:"})
            images.append({
                "type": "image",
                "source": {"type": "base64", "media_type": "image/jpeg", "data": data},
            })
        title = window.video_title
        self.recorder.step(
            "inspect",
            f"Inspected {title} at {int(time_seconds // 60)}:{int(time_seconds % 60):02d}",
            f"{len(segments)} transcript segment{'s' if len(segments) != 1 else ''}, "
            f"{len(shown)} frame{'s' if len(shown) != 1 else ''}",
        )
        summary = {
            "video_id": str(video_id),
            "video_title": title,
            "window_start_seconds": window.window_start_seconds,
            "window_end_seconds": window.window_end_seconds,
            "transcript_available": window.transcript_state == "present",
            "segments": segments,
            "frames_shown": shown,
            "inspections_remaining": MAX_INSPECTIONS - self.usage.inspections,
        }
        return [{"type": "text", "text": json.dumps(summary)}, *images], False

    def _submit(self, tool_input: dict[str, Any]) -> tuple[str, bool, Outcome | None]:
        summary = str(tool_input.get("summary", "")).strip()[:600]
        raw_items = tool_input.get("items")
        raw_items = raw_items if isinstance(raw_items, list) else []
        if tool_input.get("outcome") == "insufficient_evidence" or not raw_items:
            self.recorder.step("check", "Reported insufficient evidence", summary or "")
            return "Recorded.", False, Outcome(
                "insufficient_evidence", summary or "No inspected evidence answered this.", []
            )
        accepted, problems = validate_items(raw_items, self.scope, self.segments, self.frames)
        if problems and not self.corrected and self.usage.model_turns < MAX_TURNS:
            self.corrected = True
            self.recorder.step(
                "check", "Asked the agent to fix its sources", f"{len(problems)} problem(s)"
            )
            return (
                "Some items failed source validation:\n- " + "\n- ".join(problems)
                + "\nFix or remove those items and call submit_draft again.",
                True,
                None,
            )
        self.usage.rejected_items = len(raw_items) - len(accepted)
        self.recorder.usage(self.usage.as_dict())
        if not accepted:
            self.recorder.step("check", "No proposed moment passed source validation", "")
            return "Recorded.", False, Outcome(
                "insufficient_evidence",
                "The agent proposed moments, but none passed source validation.",
                [],
            )
        self.recorder.step(
            "check", "Validated the draft", f"{len(accepted)} source-backed moment(s)"
        )
        return "Recorded.", False, Outcome("completed", summary, accepted)


def validate_items(
    raw_items: list[Any],
    scope: dict[UUID, dict[str, Any]],
    segments: dict[tuple[UUID, int], dict[str, Any]],
    frames: dict[tuple[UUID, int], dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Keep items whose range and every cited source match records the model inspected."""
    accepted: list[dict[str, Any]] = []
    problems: list[str] = []
    for index, raw in enumerate(raw_items, 1):
        if len(accepted) >= MAX_ITEMS:
            problems.append(f"Item {index}: a draft holds at most {MAX_ITEMS} items.")
            continue
        problem, item = _validate_item(raw, scope, segments, frames)
        if problem is None and any(
            prior["video_id"] == item["video_id"]
            and min(prior["end_seconds"], item["end_seconds"])
            > max(prior["start_seconds"], item["start_seconds"])
            for prior in accepted
        ):
            problem = "overlaps an earlier item in the same video."
        if problem is None:
            accepted.append(item)
        else:
            problems.append(f"Item {index}: {problem}")
    return accepted, problems


def _validate_item(
    raw: Any,
    scope: dict[UUID, dict[str, Any]],
    segments: dict[tuple[UUID, int], dict[str, Any]],
    frames: dict[tuple[UUID, int], dict[str, Any]],
) -> tuple[str | None, dict[str, Any]]:
    if not isinstance(raw, dict):
        return "is not an object.", {}
    try:
        video_id = UUID(str(raw.get("video_id")))
        start = float(raw.get("start_seconds"))
        end = float(raw.get("end_seconds"))
    except (TypeError, ValueError):
        return "needs a selected video ID and numeric start and end times.", {}
    video = scope.get(video_id)
    if video is None:
        return "video is not one of the selected videos.", {}
    if not (math.isfinite(start) and math.isfinite(end)) or not (
        0 <= start < end <= video["duration_seconds"]
    ):
        return "range must lie inside the video with start before end.", {}
    if end - start > MAX_RANGE_SECONDS:
        return f"range is longer than {MAX_RANGE_SECONDS} seconds.", {}
    reason = str(raw.get("reason", "")).strip()
    if not reason:
        return "needs a reason.", {}
    cited = raw.get("sources") if isinstance(raw.get("sources"), list) else []
    if not cited:
        return "cites no sources.", {}
    sources: list[dict[str, Any]] = []
    for ref in cited:
        kind = ref.get("kind") if isinstance(ref, dict) else None
        ordinal = ref.get("ordinal") if isinstance(ref, dict) else None
        if kind not in ("segment", "frame") or not isinstance(ordinal, int):
            return "has a malformed source.", {}
        source = (segments if kind == "segment" else frames).get((video_id, ordinal))
        if source is None:
            return f"{kind} {ordinal} was not shown by inspect_moment for this video.", {}
        near = (
            source["start_seconds"] <= end + RANGE_TOLERANCE_SECONDS
            and source["end_seconds"] >= start - RANGE_TOLERANCE_SECONDS
        )
        if not near:
            return f"{kind} {ordinal} lies outside the proposed range.", {}
        if source not in sources:
            sources.append(source)
    evidence = sorted({"transcript" if s["kind"] == "segment" else "frame" for s in sources})
    return None, {
        "video_id": str(video_id),
        "video_title": video["title"],
        "start_seconds": round(start, 3),
        "end_seconds": round(end, 3),
        "reason": reason[:500],
        "evidence": evidence,
        "sources": sources,
    }
