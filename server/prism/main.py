from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from prism.collections import router as collections_router
from prism.config import get_settings
from prism.db import engine
from prism.demo import router as demo_router
from prism.evidence import router as evidence_router
from prism.playback import router as playback_router
from prism.research import router as research_router
from prism.search import router as search_router
from prism.search import warm_models
from prism.uploads import UploadGuard, reconcile_uploads
from prism.uploads import router as uploads_router
from prism.visual_queries import router as visual_queries_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    reconcile_uploads()
    if get_settings().preload_models:
        warm_models()
    yield
    engine.dispose()


app = FastAPI(title="Prism API", version="0.1.0", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=get_settings().allowed_host_list)
app.add_middleware(UploadGuard)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().frontend_origin],
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["Content-Type", "X-Prism-Request"],
)
app.include_router(uploads_router)
app.include_router(search_router)
app.include_router(visual_queries_router)
app.include_router(playback_router)
app.include_router(collections_router)
app.include_router(evidence_router)
app.include_router(research_router)
app.include_router(demo_router)


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    api: Literal["ok"] = "ok"
    database: Literal["ok", "unavailable"]


@app.get("/health", response_model=Health)
def health(response: Response) -> Health:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        response.status_code = 503
        return Health(status="degraded", database="unavailable")
    return Health(status="ok", database="ok")
