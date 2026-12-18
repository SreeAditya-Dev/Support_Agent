"""TriageDesk API entrypoint.

Run:  uvicorn app.main:app --reload --port 8000
Docs: http://localhost:8000/docs
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.v1.router import router as v1_router
from app.core.config import get_settings
from app.core.crypto import validate_startup
from app.core.db import dispose_engine
from app.core.logging import configure_logging
from app.core.redis import close_redis

configure_logging()
settings = get_settings()
# Fail fast outside development when CREDENTIALS_ENCRYPTION_KEY is missing or
# malformed; in development without a key this installs an ephemeral key (0).
validate_startup(settings)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    logger.info("%s v%s starting (env=%s)", settings.app_name, __version__, settings.app_env)
    try:
        yield
    finally:
        await dispose_engine()
        await close_redis()
        logger.info("connections closed")


app = FastAPI(
    title=settings.app_name,
    version=__version__,
    description="Open-source AI first-line support desk.",
    docs_url="/docs",
    openapi_url="/openapi.json",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.web_origin],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(v1_router)


@app.get("/", include_in_schema=False)
async def root() -> dict:
    return {
        "name": settings.app_name,
        "version": __version__,
        "docs": "/docs",
        "health": "/api/v1/health",
        "infra": "/api/v1/health/infra",
    }
