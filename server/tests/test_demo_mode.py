"""The hosted demo is read-only for uploads and caps research runs per day."""

import os
from uuid import uuid4

import psycopg
import pytest

DB_URL = os.environ.get("PRISM_TEST_DATABASE_URL", "").replace("+psycopg", "")
WRITE = {"X-Prism-Request": "1"}


@pytest.fixture
def demo_api(monkeypatch, request):
    monkeypatch.setenv("PRISM_DEMO_MODE", "true")
    return request.getfixturevalue("api")


def test_demo_refuses_uploads_without_adding_a_video(demo_api, sample_mp4):
    client, _ = demo_api
    with sample_mp4.open("rb") as handle:
        response = client.post(
            "/videos", headers=WRITE, files={"file": ("demo.mp4", handle, "video/mp4")}
        )

    assert response.status_code == 403
    assert response.json()["detail"] == "Uploads are turned off in this demo."
    assert client.get("/videos").json() == []


def test_demo_refuses_to_reprocess_a_failed_video(demo_api):
    client, tmp_path = demo_api
    video_id = uuid4()
    with psycopg.connect(DB_URL) as db:
        db.execute(
            "INSERT INTO videos (id, title, source_path, duration_seconds, status, "
            "visual_state) VALUES (%s, 'Broken', %s, 60, 'failed', 'failed')",
            (video_id, str(tmp_path / "source.mp4")),
        )

    for action in ("retry", "retry-visual"):
        response = client.post(f"/videos/{video_id}/{action}", headers=WRITE)
        assert response.status_code == 403
        assert response.json()["detail"] == "Uploads are turned off in this demo."
    video = client.get(f"/videos/{video_id}").json()
    assert (video["status"], video["visual_state"]) == ("failed", "failed")


@pytest.fixture
def ready_video(api):
    _, tmp_path = api
    video_id = uuid4()
    with psycopg.connect(DB_URL) as db:
        db.execute("TRUNCATE research_runs, collections CASCADE")
        db.execute(
            "INSERT INTO videos (id, title, source_path, duration_seconds, status, "
            "transcript_state, visual_state) VALUES (%s, 'Save settings', %s, 60, 'ready', "
            "'present', 'ready')",
            (video_id, str(tmp_path / "source.mp4")),
        )
    return str(video_id)


def start_run(client, video_id):
    return client.post(
        "/research-runs", headers=WRITE, json={"question": "Where?", "video_ids": [video_id]}
    )


def test_demo_stops_research_runs_at_the_daily_cap(demo_api, ready_video, monkeypatch):
    client, _ = demo_api
    monkeypatch.setenv("PRISM_DEMO_DAILY_RESEARCH_RUNS", "2")
    from prism.config import get_settings

    get_settings.cache_clear()

    assert [start_run(client, ready_video).status_code for _ in range(2)] == [201, 201]
    refused = start_run(client, ready_video)
    assert refused.status_code == 429
    assert refused.json()["detail"] == (
        "Today's demo research runs are used up. Please try again tomorrow."
    )


def test_demo_cap_counts_only_runs_started_since_midnight_utc(demo_api, ready_video, monkeypatch):
    client, _ = demo_api
    monkeypatch.setenv("PRISM_DEMO_DAILY_RESEARCH_RUNS", "1")
    from prism.config import get_settings

    get_settings.cache_clear()
    with psycopg.connect(DB_URL) as db:
        db.execute(
            "INSERT INTO research_runs (id, question, video_ids, model, created_at) "
            "VALUES (%s, 'Yesterday?', %s, 'claude-sonnet-5-5', now() - interval '1 day')",
            (uuid4(), [ready_video]),
        )

    assert start_run(client, ready_video).status_code == 201
    assert start_run(client, ready_video).status_code == 429


def test_local_use_has_no_research_cap(api, ready_video, monkeypatch):
    client, _ = api
    monkeypatch.setenv("PRISM_DEMO_DAILY_RESEARCH_RUNS", "1")
    from prism.config import get_settings

    get_settings.cache_clear()

    assert [start_run(client, ready_video).status_code for _ in range(2)] == [201, 201]


def test_api_reports_demo_settings_for_the_page(demo_api, ready_video):
    client, _ = demo_api

    assert client.get("/demo").json() == {
        "demo_mode": True, "daily_research_runs": 10, "ready_videos": 1,
    }


def test_api_reports_local_use_without_a_cap(api, ready_video):
    client, _ = api

    assert client.get("/demo").json() == {
        "demo_mode": False, "daily_research_runs": None, "ready_videos": 1,
    }
