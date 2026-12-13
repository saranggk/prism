"""What the page needs to know about the hosted demo's limits."""

from fastapi import APIRouter
from pydantic import BaseModel

from prism.config import get_settings
from prism.jobs import connect

router = APIRouter()


class DemoSettings(BaseModel):
    demo_mode: bool
    daily_research_runs: int | None  # None when research runs are not capped.
    ready_videos: int


@router.get("/demo", response_model=DemoSettings)
def demo_settings() -> DemoSettings:
    settings = get_settings()
    with connect() as db:
        ready = db.execute(
            "SELECT count(*) AS ready FROM videos WHERE status = 'ready'"
        ).fetchone()["ready"]
    return DemoSettings(
        demo_mode=settings.demo_mode,
        daily_research_runs=settings.demo_daily_research_runs if settings.demo_mode else None,
        ready_videos=ready,
    )
