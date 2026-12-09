"""The research agent proposes only validated, inspected sources and stays within bounds."""

import json
import os
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
import pytest

DB_URL = os.environ.get("PRISM_TEST_DATABASE_URL", "").replace("+psycopg", "")
WRITE = {"X-Prism-Request": "1"}


def block(kind, **fields):
    return SimpleNamespace(type=kind, **fields)


def tool(name, tool_input, tool_id=None):
    return block("tool_use", id=tool_id or f"toolu_{uuid4().hex[:8]}", name=name, input=tool_input)


def reply(*content, stop_reason="tool_use", model="claude-sonnet-5-5"):
    usage = SimpleNamespace(
        input_tokens=1000, output_tokens=200, cache_read_input_tokens=500,
        cache_creation_input_tokens=0,
    )
    return SimpleNamespace(content=list(content), stop_reason=stop_reason, usage=usage,
                           model=model)


class ScriptedClient:
    """Stands in for the Anthropic client; records each request it receives."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **params):
        self.requests.append(json.loads(json.dumps(params["messages"], default=vars)))
        self.last_params = params
        if not self.responses:
            raise AssertionError("The agent asked for more model turns than scripted.")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class Recorder:
    def __init__(self, cancel_after=None):
        self.steps = []
        self.usages = []
        self.checks = 0
        self.cancel_after = cancel_after

    def step(self, kind, label, detail):
        self.steps.append((kind, label, detail))

    def usage(self, usage):
        self.usages.append(usage)

    def cancel_requested(self):
        self.checks += 1
        return self.cancel_after is not None and self.checks > self.cancel_after


@pytest.fixture
def tutorial(api):
    """One ready tutorial with transcript segments around 12 s and two frame files."""
    _, tmp_path = api
    video_id = uuid4()
    frames = tmp_path / "frames"
    frames.mkdir()
    with psycopg.connect(DB_URL) as db:
        db.execute("TRUNCATE research_runs, collections CASCADE")
        db.execute(
            "INSERT INTO videos (id, title, source_path, duration_seconds, status, "
            "transcript_state, visual_state) VALUES (%s, 'Save settings', %s, 60, 'ready', "
            "'present', 'ready')",
            (video_id, str(tmp_path / "source.mp4")),
        )
        for ordinal, start, end, text in (
            (3, 10, 14, "Click save to store your settings"),
            (4, 40, 44, "Now we export the report"),
        ):
            db.execute(
                "INSERT INTO transcript_segments (video_id, ordinal, start_seconds, "
                "end_seconds, text, source) VALUES (%s, %s, %s, %s, %s, 'captions')",
                (video_id, ordinal, start, end, text),
            )
        for ordinal, time_seconds in ((2, 12), (8, 42)):
            path = frames / f"{ordinal}.jpg"
            path.write_bytes(b"\xff\xd8jpeg")
            db.execute(
                "INSERT INTO frames (video_id, ordinal, time_seconds, path) "
                "VALUES (%s, %s, %s, %s)",
                (video_id, ordinal, time_seconds, str(path)),
            )
    return video_id


def fake_search(monkeypatch, video_id, start=10, end=14):
    from prism import research_agent
    from prism.agent_tools import MomentSearch
    from prism.search import SearchResult

    calls = []

    def search_moments(query, video_ids, mode="combined"):
        calls.append((query, mode))
        return MomentSearch(state="results", unsearchable_video_ids=[], moments=[SearchResult(
            video_id=video_id, video_title="Save settings", start_seconds=start,
            end_seconds=end, excerpt="Click save to store your settings",
            evidence=["transcript"], preview_time_seconds=12, preview_url=None,
            playback_url=f"/videos/{video_id}/media",
        )])

    monkeypatch.setattr(research_agent, "search_moments", search_moments)
    return calls


def agent_for(client, video_id, recorder=None, clock=None):
    from prism.research_agent import ResearchAgent, load_scope

    extra = {"clock": clock} if clock else {}
    return ResearchAgent(
        client, model="claude-sonnet-5-5", effort="medium", question="Where do they save?",
        scope=load_scope([video_id]), recorder=recorder or Recorder(), **extra,
    )


def item(video_id, sources, start=10, end=14):
    return {"video_id": str(video_id), "start_seconds": start, "end_seconds": end,
            "reason": "The narrator says to click save.", "sources": sources}


def test_draft_cites_only_inspected_sources_and_reports_usage(tutorial, monkeypatch):
    searches = fake_search(monkeypatch, tutorial)
    client = ScriptedClient(
        reply(block("thinking", thinking=""), tool("search_moments",
              {"query": "save settings", "mode": "transcript"})),
        reply(tool("inspect_moment", {"video_id": str(tutorial), "time_seconds": 12})),
        reply(tool("submit_draft", {"outcome": "draft", "summary": "Found the save step.",
              "items": [item(tutorial, [{"kind": "segment", "ordinal": 3},
                                        {"kind": "frame", "ordinal": 2}])]})),
    )
    recorder = Recorder()
    outcome = agent_for(client, tutorial, recorder).run()

    assert outcome.status == "completed"
    assert outcome.summary == "Found the save step."
    [draft] = outcome.items
    assert (draft["start_seconds"], draft["end_seconds"]) == (10, 14)
    assert draft["evidence"] == ["frame", "transcript"]
    assert [(s["kind"], s["ordinal"]) for s in draft["sources"]] == [("segment", 3), ("frame", 2)]
    assert searches == [("save settings", "transcript")]
    assert [step[0] for step in recorder.steps] == ["search", "inspect", "check"]
    # The inspection sends the nearby frame to the model as an image.
    inspection = client.requests[2][-1]["content"][0]["content"]
    assert any(part["type"] == "image" for part in inspection)
    # The video scope is fixed by Prism, and the history is append-only.
    assert client.requests[0][0]["content"].startswith("Question: Where do they save?")
    assert client.last_params["fallbacks"] == "default"
    usage = recorder.usages[-1]
    assert (usage["model_turns"], usage["searches"], usage["inspections"]) == (3, 1, 1)
    assert usage["estimated_cost_usd"] == pytest.approx(3 * (1000 * 2 + 200 * 10 + 500 * 0.1) / 1e6)


def test_invalid_sources_get_one_correction_then_are_dropped(tutorial, monkeypatch):
    fake_search(monkeypatch, tutorial)
    uninspected = [item(tutorial, [{"kind": "segment", "ordinal": 4}], start=40, end=44)]
    client = ScriptedClient(
        reply(tool("inspect_moment", {"video_id": str(tutorial), "time_seconds": 12})),
        reply(tool("submit_draft", {"outcome": "draft", "summary": "", "items": uninspected})),
        reply(tool("submit_draft", {"outcome": "draft", "summary": "", "items": [
            item(tutorial, [{"kind": "segment", "ordinal": 3}], start=30, end=35),
        ]})),
    )
    recorder = Recorder()
    outcome = agent_for(client, tutorial, recorder).run()

    correction = client.requests[2][-1]["content"][0]
    assert correction["is_error"] is True
    assert "segment 4 was not shown by inspect_moment" in correction["content"]
    assert outcome.status == "insufficient_evidence"
    assert outcome.items == []
    assert recorder.usages[-1]["rejected_items"] == 1


def test_context_frame_without_inspection_and_other_videos_are_rejected(tutorial):
    from prism.research_agent import load_scope, validate_items

    scope = load_scope([tutorial])
    segment = {"kind": "segment", "ordinal": 3, "start_seconds": 10, "end_seconds": 14,
               "text": "Click save"}
    accepted, problems = validate_items(
        [
            item(tutorial, [{"kind": "frame", "ordinal": 2}]),
            item(uuid4(), [{"kind": "segment", "ordinal": 3}]),
            item(tutorial, [{"kind": "segment", "ordinal": 3}], start=10, end=70),
            item(tutorial, []),
            item(tutorial, [{"kind": "segment", "ordinal": 3}]),
            item(tutorial, [{"kind": "segment", "ordinal": 3}], start=11, end=13),
        ],
        scope, {(tutorial, 3): segment}, {},
    )
    assert len(accepted) == 1
    assert [problem.split(":")[0] for problem in problems] == [
        "Item 1", "Item 2", "Item 3", "Item 4", "Item 6"
    ]
    assert "overlaps an earlier item" in problems[-1]


def test_insufficient_evidence_is_a_result_not_a_failure(tutorial, monkeypatch):
    fake_search(monkeypatch, tutorial)
    client = ScriptedClient(
        reply(tool("search_moments", {"query": "export csv", "mode": "combined"})),
        reply(tool("submit_draft", {"outcome": "insufficient_evidence",
                                    "summary": "No CSV export appears.", "items": []})),
    )
    outcome = agent_for(client, tutorial).run()
    assert (outcome.status, outcome.summary, outcome.items) == (
        "insufficient_evidence", "No CSV export appears.", []
    )


def test_search_budget_turn_limit_and_final_turn_warning(tutorial, monkeypatch):
    from prism.research_agent import MAX_SEARCHES, MAX_TURNS, RunFailed

    calls = fake_search(monkeypatch, tutorial)
    client = ScriptedClient(*[
        reply(tool("search_moments", {"query": f"try {n}", "mode": "combined"}))
        for n in range(MAX_TURNS)
    ])
    with pytest.raises(RunFailed, match="12-turn limit"):
        agent_for(client, tutorial).run()
    assert len(calls) == MAX_SEARCHES
    fifth = client.requests[MAX_SEARCHES + 1][-1]["content"][0]
    assert fifth["is_error"] is True and "Search limit reached" in fifth["content"]
    final = client.requests[-1][-1]["content"]
    assert final[-1] == {"type": "text", "text": "One model turn remains. Call submit_draft now."}


def test_time_limit_refusal_and_cancellation_stop_the_run(tutorial, monkeypatch):
    from prism.research_agent import Cancelled, RunFailed

    fake_search(monkeypatch, tutorial)
    ticks = iter([0, 0, 500])
    client = ScriptedClient(reply(tool("search_moments", {"query": "a", "mode": "visual"})))
    with pytest.raises(RunFailed, match="240-second limit"):
        agent_for(client, tutorial, clock=lambda: next(ticks)).run()

    client = ScriptedClient(reply(block("text", text="No."), stop_reason="refusal"))
    with pytest.raises(RunFailed, match="declined"):
        agent_for(client, tutorial).run()

    client = ScriptedClient(reply(tool("search_moments", {"query": "a", "mode": "visual"})))
    with pytest.raises(Cancelled):
        agent_for(client, tutorial, Recorder(cancel_after=1)).run()


def test_run_lifecycle_api_saves_an_edited_draft_atomically(api, tutorial, monkeypatch):
    from prism.research import execute_run

    client_api, _ = api
    assert client_api.post(headers=WRITE, url="/research-runs", json={
        "question": "  ", "video_ids": [str(tutorial)]}).status_code == 422
    assert client_api.post(headers=WRITE, url="/research-runs", json={
        "question": "Where?", "video_ids": [str(uuid4())]}).status_code == 422

    created = client_api.post(headers=WRITE, url="/research-runs", json={
        "question": "Where do they save?", "video_ids": [str(tutorial)]})
    assert created.status_code == 201
    run = created.json()
    assert (run["status"], run["model"], run["items"]) == ("queued", "claude-sonnet-5-5", [])
    with psycopg.connect(DB_URL) as db:
        assert db.execute(
            "SELECT count(*) FROM pgqueuer WHERE entrypoint = 'research_run' AND payload = %s",
            (run["id"].encode(),),
        ).fetchone()[0] == 1

    fake_search(monkeypatch, tutorial)
    execute_run(UUID(run["id"]), client=ScriptedClient(
        reply(tool("inspect_moment", {"video_id": str(tutorial), "time_seconds": 12})),
        reply(tool("submit_draft", {"outcome": "draft", "summary": "Found it.", "items": [
            item(tutorial, [{"kind": "frame", "ordinal": 2}], start=11, end=13)]})),
    ))
    done = client_api.get(f"/research-runs/{run['id']}").json()
    assert done["status"] == "completed"
    assert done["items"][0]["sources"][0]["frame_url"] == f"/videos/{tutorial}/frames/2"
    assert done["items"][0]["evidence"] == ["frame"]
    assert [step["kind"] for step in done["steps"]] == ["inspect", "check"]
    assert done["usage"]["duration_seconds"] is not None
    late_cancel = client_api.post(headers=WRITE, url=f"/research-runs/{run['id']}/cancel")
    assert late_cancel.status_code == 409

    save_url = f"/research-runs/{run['id']}/collection"
    outside = client_api.post(headers=WRITE, url=save_url, json={
        "title": "Draft", "items": [
            {"video_id": str(tutorial), "start_seconds": 9, "end_seconds": 15, "note": "ok"},
            {"video_id": str(tutorial), "start_seconds": 50, "end_seconds": 90, "note": "bad"},
        ]})
    assert outside.status_code == 422
    assert client_api.get("/collections").json() == []

    saved = client_api.post(headers=WRITE, url=f"/research-runs/{run['id']}/collection", json={
        "title": "Save step", "items": [
            {"video_id": str(tutorial), "start_seconds": 9, "end_seconds": 15,
             "note": "Edited range"}]})
    assert saved.status_code == 201
    assert [(i["start_seconds"], i["note"]) for i in saved.json()["items"]] == [
        (9, "Edited range")
    ]
    assert client_api.get(f"/research-runs/{run['id']}").json()["collection_id"] == \
        saved.json()["id"]


def test_failed_cancelled_and_credentialless_runs_create_no_collection(api, tutorial):
    import anthropic
    import httpx2

    from prism.research import execute_run, reconcile_interrupted_runs

    client_api, _ = api

    def start():
        return client_api.post(headers=WRITE, url="/research-runs", json={
            "question": "Where?", "video_ids": [str(tutorial)]}).json()["id"]

    queued = start()
    cancelled = client_api.post(headers=WRITE, url=f"/research-runs/{queued}/cancel")
    assert cancelled.json()["status"] == "cancelled"
    execute_run(UUID(queued), client=ScriptedClient())  # A cancelled run is never claimed.
    assert client_api.get(f"/research-runs/{queued}").json()["status"] == "cancelled"

    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    denied = anthropic.AuthenticationError(
        "invalid x-api-key", response=httpx2.Response(401, request=request), body=None
    )
    failed = start()
    execute_run(UUID(failed), client=ScriptedClient(denied))
    run = client_api.get(f"/research-runs/{failed}").json()
    assert run["status"] == "failed"
    assert "ANTHROPIC_API_KEY" in run["error"]
    saved = client_api.post(headers=WRITE, url=f"/research-runs/{failed}/collection", json={
        "title": "Nope", "items": [
            {"video_id": str(tutorial), "start_seconds": 1, "end_seconds": 2}]})
    assert saved.status_code == 409

    unconfigured = start()
    no_key = TypeError("Could not resolve authentication method. Expected one of api_key")
    execute_run(UUID(unconfigured), client=ScriptedClient(no_key))
    assert "ANTHROPIC_API_KEY" in client_api.get(f"/research-runs/{unconfigured}").json()["error"]

    stranded = start()
    with psycopg.connect(DB_URL) as db:
        db.execute("UPDATE research_runs SET status = 'running' WHERE id = %s", (stranded,))
    reconcile_interrupted_runs()
    assert client_api.get(f"/research-runs/{stranded}").json()["status"] == "failed"
    assert client_api.get("/collections").json() == []
