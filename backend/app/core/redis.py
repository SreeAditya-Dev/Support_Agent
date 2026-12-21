"""Redis client + small cache helpers.

Redis is used for three things in this project, in this order of importance:

1. Cache (exact + semantic FAQ answers) — the L0 layer of the model ladder.
2. Rate limiting + per-org cost budgets.
3. The Arq job queue (Week 2).

Keys are namespaced `td:` so a shared Redis instance stays debuggable.
"""

from __future__ import annotations

import json
import logging
import time
from functools import lru_cache
from typing import Any

from redis.asyncio import Redis, from_url

from app.core.config import get_settings

logger = logging.getLogger(__name__)

KEY_PREFIX = "td:"


@lru_cache(maxsize=1)
def get_redis() -> Redis:
    settings = get_settings()
    client: Redis = from_url(
        settings.redis_url,
        encoding="utf-8",
        decode_responses=True,
        socket_connect_timeout=5,
        socket_timeout=5,
        health_check_interval=30,
    )
    logger.info("redis client: %s", _redact(settings.redis_url))
    return client


def _redact(url: str) -> str:
    """`redis://default:pw@host:port` -> `redis://default:***@host:port`."""
    if "@" not in url:
        return url
    scheme, _, rest = url.partition("://")
    credentials, _, host = rest.rpartition("@")
    user = credentials.split(":", 1)[0] if ":" in credentials else ""
    return f"{scheme}://{user}:***@{host}" if user else f"{scheme}://***@{host}"


async def close_redis() -> None:
    if get_redis.cache_info().currsize:
        await get_redis().aclose()


async def ping_redis() -> dict[str, object]:
    """Readiness probe. Never raises."""
    started = time.perf_counter()
    try:
        client = get_redis()
        await client.ping()
        info = await client.info("server")
        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        return {
            "ok": True,
            "latency_ms": latency_ms,
            "version": info.get("redis_version", "unknown"),
            "mode": info.get("redis_mode", "unknown"),
        }
    except Exception as exc:  # noqa: BLE001 - readiness probes must not raise
        return {
            "ok": False,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "error": f"{type(exc).__name__}: {exc}",
        }


# --------------------------------------------------------------------------- #
# cache helpers — L0 of the model ladder
# --------------------------------------------------------------------------- #
def cache_key(*parts: str) -> str:
    return KEY_PREFIX + ":".join(parts)


async def cache_get_json(key: str) -> Any | None:
    raw = await get_redis().get(key)
    return json.loads(raw) if raw is not None else None


async def cache_set_json(key: str, value: Any, ttl_seconds: int = 3600) -> None:
    await get_redis().set(key, json.dumps(value), ex=ttl_seconds)


async def cache_delete(*keys: str) -> int:
    if not keys:
        return 0
    return int(await get_redis().delete(*keys))


async def incr_in_window(key: str, window_seconds: int) -> tuple[int, int]:
    """Count one hit in a fixed window; returns ``(count, seconds_until_window_ends)``.

    INCR and EXPIRE NX run in one transaction, so a crash between them can never leave a
    counter without a TTL (which would block a caller forever). The window starts at the
    first hit and later hits never extend it.
    """
    pipe = get_redis().pipeline(transaction=True)
    pipe.incr(key)
    pipe.expire(key, window_seconds, nx=True)
    pipe.ttl(key)
    count, _, ttl = await pipe.execute()
    return int(count), int(ttl) if int(ttl) > 0 else window_seconds
