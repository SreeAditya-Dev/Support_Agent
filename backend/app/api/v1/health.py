"""Health + readiness endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from app import __version__
from app.core.config import get_settings
from app.core.db import ping_database
from app.core.redis import ping_redis
from app.domain.schemas import ProviderStatus

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "app": settings.app_name,
        "version": __version__,
        "env": settings.app_env,
    }


@router.get("/health/infra")
async def health_infra(response: Response) -> dict:
    """Dependency probe: Postgres (+pgvector) and Redis.

    Returns 503 when either dependency is down so a load balancer can act on it.
    """
    database, cache = await _infra()
    if not (database["ok"] and cache["ok"]):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "ok" if database["ok"] and cache["ok"] else "degraded",
        "database": database,
        "cache": cache,
    }


async def _infra() -> tuple[dict, dict]:
    return await ping_database(), await ping_redis()


@router.get("/providers", response_model=ProviderStatus)
async def providers() -> ProviderStatus:
    settings = get_settings()
    return ProviderStatus(
        decision=settings.decision_provider,
        embedding=settings.embedding_provider,
        generation=settings.generation_provider,
    )
