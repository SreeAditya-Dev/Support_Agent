"""Arq worker: runs background jobs off the API process.

Run:  python -m arq app.worker.WorkerSettings        (from ``backend/``, venv active)

It needs the same ``.env`` as the API (database, Redis, ``CREDENTIALS_ENCRYPTION_KEY``): jobs
decrypt each org's provider keys. Without that key in development the worker generates its
own ephemeral key and cannot read keys the API stored, so set it in ``.env``.

On Windows set ``PYTHONUTF8=1``: Arq logs a ``→`` that the default console encoding cannot
print (a noisy logging error, not a job failure).
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from arq import func

from app.core.config import get_settings
from app.core.crypto import validate_startup
from app.core.db import dispose_engine
from app.core.logging import configure_logging
from app.core.queue import (
    HEALTH_CHECK_KEY,
    QUEUE_NAME,
    TRIAGE_JOB,
    WORKER_HEARTBEAT_SECONDS,
    redis_settings,
)
from app.core.redis import close_redis
from app.services import auto_triage

logger = logging.getLogger(__name__)
settings = get_settings()


async def triage_ticket(ctx: dict[str, Any], org_id: str, ticket_id: str) -> None:
    """Route and/or draft for one new ticket. Never raises: a failure leaves it for an agent."""
    await auto_triage.run_in_background(UUID(org_id), UUID(ticket_id))


async def on_startup(ctx: dict[str, Any]) -> None:
    configure_logging()
    validate_startup(settings)
    logger.info("worker started (max_jobs=%s)", settings.worker_max_jobs)


async def on_shutdown(ctx: dict[str, Any]) -> None:
    await dispose_engine()
    await close_redis()


class WorkerSettings:
    # Arq looks these up by attribute name; the job name is the function's ``__name__``.
    functions = [func(triage_ticket, name=TRIAGE_JOB)]
    queue_name = QUEUE_NAME
    health_check_key = HEALTH_CHECK_KEY
    health_check_interval = WORKER_HEARTBEAT_SECONDS
    redis_settings = redis_settings()
    on_startup = on_startup
    on_shutdown = on_shutdown
    max_jobs = settings.worker_max_jobs
    job_timeout = settings.worker_job_timeout_seconds
    # A job in flight when the worker dies or restarts is run again, up to this many times.
    max_tries = 3
    keep_result = 300
    # Upstash bills per command; the default 0.5 s poll would be ~170k idle commands a day.
    poll_delay = 2.0
