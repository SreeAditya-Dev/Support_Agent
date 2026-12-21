"""Arq job queue on the shared Redis (the API side: connect and enqueue).

The worker itself is ``app.worker``. Keys live under ``td:triage`` so a shared Redis stays
readable. ``enqueue_triage`` answers "did a live worker take this?": ``False`` means the
caller must run the work itself (queue off, no worker heartbeat, or Redis unreachable).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from uuid import UUID

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from arq.constants import health_check_key_suffix

from app.core.config import get_settings

logger = logging.getLogger(__name__)

QUEUE_NAME = "td:triage"
HEALTH_CHECK_KEY = QUEUE_NAME + health_check_key_suffix
# The worker rewrites its heartbeat this often; the key expires a second after, so a dead
# worker stops looking alive within ~30 s.
WORKER_HEARTBEAT_SECONDS = 30
TRIAGE_JOB = "triage_ticket"
# Give the request a moment to commit the new ticket before the worker looks for it.
_START_DELAY = timedelta(seconds=1)
_KEEP_RESULT_SECONDS = 300

_pool: ArqRedis | None = None
_pool_lock = asyncio.Lock()


def redis_settings() -> RedisSettings:
    """Connection settings from ``REDIS_URL`` (``rediss://`` turns TLS on)."""
    return RedisSettings.from_dsn(get_settings().redis_url)


async def _get_pool() -> ArqRedis:
    global _pool
    async with _pool_lock:
        if _pool is None:
            # Fail fast: a slow or dead Redis must not hold up creating a ticket.
            settings = redis_settings()
            settings.conn_timeout = 3
            settings.conn_retries = 1
            _pool = await create_pool(settings, default_queue_name=QUEUE_NAME)
        return _pool


async def close_queue() -> None:
    global _pool
    if _pool is not None:
        await _pool.aclose()
        _pool = None


async def enqueue_triage(org_id: UUID, ticket_id: UUID) -> bool:
    """Queue triage for one ticket. ``True`` when a live worker owns it, else ``False``."""
    if not get_settings().triage_queue_enabled:
        return False
    try:
        pool = await _get_pool()
        if not await pool.exists(HEALTH_CHECK_KEY):
            logger.warning("triage queue: no worker is running; triaging in the API process")
            return False
        # One job per ticket: a duplicate enqueue returns None and is already covered.
        await pool.enqueue_job(
            TRIAGE_JOB,
            str(org_id),
            str(ticket_id),
            _job_id=f"triage:{ticket_id}",
            _defer_by=_START_DELAY,
            _expires=timedelta(minutes=30),
            _queue_name=QUEUE_NAME,
        )
        return True
    except Exception:  # noqa: BLE001 - any queue failure falls back to running in-process
        logger.warning("triage queue unavailable; triaging in the API process", exc_info=True)
        return False


__all__ = ["close_queue", "enqueue_triage", "redis_settings"]
