"""Database engine + session plumbing.

The configured `DATABASE_URL` is a plain libpq URL (`postgresql://…?sslmode=require`).
SQLAlchemy needs the asyncpg driver, and asyncpg rejects a few libpq-only query
params. `normalize_url()` does that translation once, so every caller — the API,
the worker, the migration scripts — gets a URL that actually connects.

Neon's `-pooler` endpoints run pgBouncer in transaction mode, which cannot keep
server-side prepared statements across transactions. Connecting through the pooler
without disabling the statement cache produces intermittent
`DuplicatePreparedStatementError`. `build_engine()` detects the pooler host and
turns the cache off automatically.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings

logger = logging.getLogger(__name__)

# Query params libpq understands but asyncpg does not. `channel_binding` is
# emitted by Neon's connection-string generator and breaks asyncpg outright.
_LIBPQ_ONLY_PARAMS = frozenset({"channel_binding", "gssencmode", "target_session_attrs"})

# libpq spells TLS policy `sslmode`; asyncpg spells it `ssl`. Both accept the same
# values (disable/allow/prefer/require/verify-ca/verify-full).
_SSLMODE_VALUES = frozenset({"disable", "allow", "prefer", "require", "verify-ca", "verify-full"})


def normalize_url(raw: str) -> URL:
    """Turn a libpq-style Postgres URL into one the asyncpg dialect accepts."""
    url = make_url(raw)
    if url.drivername in {"postgres", "postgresql"}:
        url = url.set(drivername="postgresql+asyncpg")

    query = {key: value for key, value in url.query.items() if key not in _LIBPQ_ONLY_PARAMS}

    sslmode = query.pop("sslmode", None)
    if sslmode is not None and "ssl" not in query:
        query["ssl"] = sslmode if str(sslmode).lower() in _SSLMODE_VALUES else "require"

    return url.set(query=query)


def is_pooled_endpoint(url: URL) -> bool:
    """Neon / Supabase / most managed poolers put `-pooler` (or pgbouncer) in the host."""
    host = (url.host or "").lower()
    return "-pooler" in host or "pgbouncer" in host


def direct_url(raw: str) -> URL:
    """Same connection string, minus the pooler.

    Neon exposes `ep-xxx-pooler.region.aws.neon.tech` (PgBouncer, transaction
    mode) and `ep-xxx.region.aws.neon.tech` (direct, session mode). Alembic and
    `CREATE INDEX CONCURRENTLY` need the direct endpoint; runtime prefers the
    pooler. Stripping the suffix is the documented mapping between the two.
    """
    url = normalize_url(raw)
    host = url.host or ""
    if "-pooler" in host:
        url = url.set(host=host.replace("-pooler", ""))
    return url


def migration_url() -> URL:
    """URL for migrations/DDL: `DATABASE_URL_DIRECT` if set, else derived."""
    settings = get_settings()
    return direct_url(settings.database_url_direct or settings.database_url)


def build_engine(url: URL) -> AsyncEngine:
    settings = get_settings()
    connect_args: dict[str, object] = {"server_settings": {"application_name": "triagedesk"}}
    if is_pooled_endpoint(url):
        # Transaction-mode pooling cannot survive server-side prepared statements.
        # `statement_cache_size` is the asyncpg kwarg; `prepared_statement_cache_size`
        # is a libpq/SQLAlchemy-level knob and MUST NOT be forwarded to asyncpg.
        connect_args["statement_cache_size"] = 0
    return create_async_engine(
        url,
        pool_pre_ping=settings.db_pool_pre_ping,
        pool_size=5,
        max_overflow=5,
        pool_recycle=settings.db_pool_recycle_seconds,
        connect_args=connect_args,
    )


@lru_cache(maxsize=1)
def get_engine() -> AsyncEngine:
    settings = get_settings()
    url = normalize_url(settings.database_url)
    logger.info(
        "db engine: host=%s db=%s pooled=%s driver=%s",
        url.host,
        url.database,
        is_pooled_endpoint(url),
        url.drivername,
    )
    return build_engine(url)


@lru_cache(maxsize=1)
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=get_engine(),
        expire_on_commit=False,
        autoflush=False,
    )


async def set_org_id(session: AsyncSession, org_id: uuid.UUID) -> None:
    """Scope the current transaction to one org via ``SET LOCAL app.org_id``.

    ``SET LOCAL`` lives only until the transaction ends, which matches the
    per-request transaction in ``app/api/deps.py:get_db``. Never use plain
    ``SET`` here: Neon's transaction-mode pooler does not preserve session
    state across transactions, so a stale org could leak into the next request.

    The caller must already hold a transaction (``get_db`` opens one before
    yielding, and the test fixtures join an outer transaction). ``current_setting``
    is read with the missing-parameter flag so an unset GUC yields ``NULL`` and
    the policy fails closed instead of erroring.

    ``SET LOCAL`` does not accept parameter placeholders, so the UUID is inlined
    as a quoted literal. ``org_id`` is always a UUID generated by the application
    (never user input), so this is injection-safe.
    """
    await session.execute(text(f"SET LOCAL app.org_id = '{org_id}'"))


# Non-bypass role created by migration 0006. Requests run as it so RLS applies.
APP_DB_ROLE = "triagedesk_app"


async def scope_to_org(session: AsyncSession, org_id: uuid.UUID) -> None:
    """Enforce RLS for the rest of this transaction: switch role, then set the org.

    The owner login role bypasses RLS on Neon, so the policies only bite after
    switching to ``triagedesk_app``. Both settings are transaction-local, which
    keeps them from leaking through the transaction-mode pooler. Must run inside
    a transaction.

    Both GUCs are set by a single ``SELECT set_config(...)`` statement because a
    remote round trip dominates request latency: two separate ``SET LOCAL``
    statements cost twice as much as one. ``set_config(..., true)`` has the same
    transaction-local semantics as ``SET LOCAL``.
    """
    await session.execute(
        text(
            "SELECT set_config('role', :role, true), "
            "set_config('app.org_id', :org_id, true)"
        ),
        {"role": APP_DB_ROLE, "org_id": str(org_id)},
    )


async def reset_scope(session: AsyncSession) -> None:
    """Drop back to the owner role and clear the org, within the current transaction.

    Used by test fixtures that share one outer transaction across requests.
    """
    await session.execute(text("RESET ROLE"))
    await session.execute(text("RESET app.org_id"))


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency."""
    async with get_sessionmaker()() as session:
        yield session


async def dispose_engine() -> None:
    if get_engine.cache_info().currsize:
        await get_engine().dispose()


async def ping_database() -> dict[str, object]:
    """Cheap readiness probe. Never raises — reports the failure instead."""
    started = time.perf_counter()
    try:
        async with get_engine().connect() as connection:
            version = (await connection.execute(text("SELECT version()"))).scalar_one()
            vector = (
                await connection.execute(
                    text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
                )
            ).scalar_one_or_none()
        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        return {
            "ok": True,
            "latency_ms": latency_ms,
            "server": str(version).split(" on ")[0],
            "pgvector": vector or "not installed",
        }
    except Exception as exc:  # noqa: BLE001 - readiness probes must not raise
        return {
            "ok": False,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "error": f"{type(exc).__name__}: {exc}",
        }
