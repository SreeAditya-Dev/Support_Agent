"""TriageDesk API entrypoint.

Run:  uvicorn app.main:app --reload --port 8000
Docs: http://localhost:8000/docs
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import __version__
from app.api.v1.router import router as v1_router
from app.core.body_limit import MaxBodySizeMiddleware
from app.core.config import get_settings
from app.core.crypto import validate_startup
from app.core.db import dispose_engine
from app.core.logging import configure_logging
from app.core.queue import close_queue
from app.core.redis import close_redis
from app.providers.base import ModelBindingError, ProviderUnavailableError
from app.services.budget import BudgetExceededError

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
        await close_queue()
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

def _body_limit_for(path: str) -> int:
    """Knowledge routes take uploads and pasted documents; everything else is small JSON."""
    if path.startswith("/api/v1/kb"):
        return settings.max_kb_request_body_bytes
    return settings.max_request_body_bytes


# Added before CORS so CORS wraps it: a 413 still carries the CORS headers the browser needs.
app.add_middleware(MaxBodySizeMiddleware, limit_for_path=_body_limit_for)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.web_origin],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(v1_router)


@app.exception_handler(BudgetExceededError)
async def budget_exceeded(_: Request, exc: BudgetExceededError) -> JSONResponse:
    """The org spent its monthly model budget and the owner chose ``block`` mode."""
    logger.warning("model budget exhausted: %s", exc)
    return JSONResponse(
        status_code=402,
        content={
            "detail": (
                "This organization's monthly model budget is used up. "
                "An owner can raise the budget or change the enforcement mode."
            )
        },
    )


@app.exception_handler(ModelBindingError)
async def model_binding_error(_: Request, exc: ModelBindingError) -> JSONResponse:
    """The org's configured model is broken. Say so plainly (the text holds no secrets)."""
    logger.warning("model binding unavailable: %s", exc)
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(ProviderUnavailableError)
async def provider_unavailable(_: Request, exc: ProviderUnavailableError) -> JSONResponse:
    """A model provider is down or rate-limited.

    Without this the error escapes as a bare 500, which skips the CORS middleware, so the
    browser reports a CORS failure instead of the real problem. The specifics stay in the
    log; the client gets a stable, retryable message.
    """
    logger.warning("model provider unavailable: %s", exc)
    return JSONResponse(
        status_code=503,
        content={"detail": "A model provider is unavailable right now. Try again shortly."},
    )


@app.get("/", include_in_schema=False)
async def root() -> dict:
    return {
        "name": settings.app_name,
        "version": __version__,
        "docs": "/docs",
        "health": "/api/v1/health",
        "infra": "/api/v1/health/infra",
    }
