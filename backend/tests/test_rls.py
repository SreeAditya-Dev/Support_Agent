"""Postgres Row Level Security (RLS) integration tests.

Verifies that ``SET LOCAL app.org_id`` scopes all org-scoped business tables to
the current org at the database level (RLS + ``FORCE``), so a session scoped to
org A cannot read or write org B's rows.

The application enforces the org scope in ``app/api/deps.py:get_current_user``,
which calls ``set_org_id`` inside the per-request transaction opened by
``get_db``. These tests exercise RLS directly at the database level.

Important: the app's configured database user (``neondb_owner``) is a member of
``neon_superuser`` and therefore has ``BYPASSRLS``, so RLS does *not* apply to
it. To prove RLS actually blocks cross-tenant access, these tests connect as a
dedicated, non-superuser, non-BYPASSRLS role created for the test.

Gated by ``RUN_DB_TESTS=1`` — nothing survives a run.

    $env:RUN_DB_TESTS = "1"
    .\\.venv\\Scripts\\python.exe -m pytest tests/test_rls.py -q
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.core.db import normalize_url, scope_to_org, set_org_id

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_DB_TESTS") != "1",
    reason="Postgres integration tests are opt-in: set RUN_DB_TESTS=1",
)

# Business tables protected by RLS (see migration 0005). ``organizations`` and
# ``users`` are deliberately excluded: the former has no ``org_id`` column (it is
# the tenant root), the latter is queried cross-org during login and created
# during registration before any org context exists. ``ticket_messages`` and
# ``routing_decisions`` are scoped through their parent ``tickets`` row (no
# ``org_id`` column of their own).
RLS_TABLES: tuple[str, ...] = (
    "teams",
    "tickets",
    "kb_documents",
    "kb_chunks",
    "suggestions",
    "escalations",
    "feedback",
    "model_calls",
    "agent_runs",
    "agent_steps",
    # Phase 1 (migration 0008): departments tree, membership, audit log.
    "departments",
    "user_departments",
    "audit_log",
    # Phase 2 (migration 0009): role presets, overrides, agent profiles.
    "role_presets",
    "user_permission_overrides",
    "agent_profiles",
)

# A dedicated, non-superuser, non-BYPASSRLS role so RLS actually applies.
_RLS_APP_USER = "triagedesk_rls_app"
_RLS_APP_PASSWORD = "rls-app-test-password-do-not-use-in-production"


def _rls_app_url() -> URL:
    """The test database URL re-based on the restricted RLS-app role."""
    url = normalize_url(get_settings().test_database_url or get_settings().database_url)
    return url.set(username=_RLS_APP_USER, password=_RLS_APP_PASSWORD)


async def _ensure_rls_app_role(admin_engine: AsyncEngine) -> None:
    """Create the restricted role (idempotent) and grant it table privileges."""
    # Role names are identifiers and cannot be bound as parameters; both values
    # are hardcoded constants, so interpolating them is injection-safe.
    async with admin_engine.connect() as conn:
        async with conn.begin():
            await conn.execute(
                text(
                    f"""
                    DO $$
                    BEGIN
                        IF NOT EXISTS (
                            SELECT 1 FROM pg_roles WHERE rolname = '{_RLS_APP_USER}'
                        ) THEN
                            CREATE ROLE {_RLS_APP_USER} LOGIN
                                PASSWORD '{_RLS_APP_PASSWORD}'
                                NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
                        END IF;
                    END $$;
                    """
                )
            )
        async with conn.begin():
            await conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {_RLS_APP_USER}"))
            await conn.execute(
                text(
                    f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {_RLS_APP_USER}"
                )
            )


@pytest.fixture
async def rls_session() -> AsyncIterator[AsyncSession]:
    """A session as the restricted role, so RLS is actually enforced."""
    settings = get_settings()
    admin_url = normalize_url(settings.test_database_url or settings.database_url)
    admin_engine = create_async_engine(admin_url, poolclass=NullPool)
    try:
        await _ensure_rls_app_role(admin_engine)
        engine = create_async_engine(_rls_app_url(), poolclass=NullPool)
        try:
            async with engine.connect() as conn:
                session = AsyncSession(bind=conn, expire_on_commit=False)
                try:
                    yield session
                finally:
                    await session.close()
        finally:
            await engine.dispose()
    finally:
        await admin_engine.dispose()


async def insert_org(session: AsyncSession, *, name: str, slug: str) -> UUID:
    result = await session.execute(
        text(
            "INSERT INTO organizations (name, slug) VALUES (:name, :slug) RETURNING id"
        ),
        {"name": name, "slug": slug},
    )
    await session.flush()
    return result.scalar_one()


async def insert_ticket(session: AsyncSession, *, org_id: UUID, subject: str) -> UUID:
    result = await session.execute(
        text(
            "INSERT INTO tickets (org_id, subject, body) "
            "VALUES (:oid, :sub, :body) RETURNING id"
        ),
        {"oid": str(org_id), "sub": subject, "body": "body"},
    )
    await session.flush()
    return result.scalar_one()


async def test_rls_policies_enabled_and_forced(rls_session: AsyncSession) -> None:
    """RLS is enabled + forced and the ``org_isolation`` policy exists on each table."""
    for table in RLS_TABLES:
        forced = await rls_session.scalar(
            text("SELECT relforcerowsecurity FROM pg_class WHERE relname = :t"),
            {"t": table},
        )
        assert forced is True, f"{table}: RLS not forced"

        policy = await rls_session.scalar(
            text(
                "SELECT 1 FROM pg_policies "
                "WHERE tablename = :t AND policyname = 'org_isolation'"
            ),
            {"t": table},
        )
        assert policy is not None, f"{table}: org_isolation policy missing"


async def test_rls_blocks_cross_tenant_reads(rls_session: AsyncSession) -> None:
    """A session scoped to org A cannot see org B's tickets at the DB level."""
    org_a = await insert_org(rls_session, name="Org Alpha", slug="alpha")
    org_b = await insert_org(rls_session, name="Org Beta", slug="beta")

    # Inserts are checked by WITH CHECK, so each ticket is written under its own org.
    await set_org_id(rls_session, org_a)
    ticket_a = await insert_ticket(rls_session, org_id=org_a, subject="Alpha ticket")
    await set_org_id(rls_session, org_b)
    ticket_b = await insert_ticket(rls_session, org_id=org_b, subject="Beta ticket")

    # Scope to org A: org B's row must be hidden by RLS.
    await set_org_id(rls_session, org_a)
    rows_a = await rls_session.execute(
        text("SELECT id, subject FROM tickets ORDER BY subject")
    )
    ids_a = {str(row.id) for row in rows_a}
    subjects_a = {row.subject for row in rows_a}
    assert str(ticket_a) in ids_a
    assert str(ticket_b) not in ids_a
    assert "Beta ticket" not in subjects_a

    # Scope to org B: mirror.
    await set_org_id(rls_session, org_b)
    ids_b = {
        str(row.id)
        for row in await rls_session.execute(text("SELECT id FROM tickets"))
    }
    assert str(ticket_b) in ids_b
    assert str(ticket_a) not in ids_b


async def test_rls_blocks_cross_tenant_insert(rls_session: AsyncSession) -> None:
    """``WITH CHECK`` rejects inserts into another org while scoped to org A."""
    org_a = await insert_org(rls_session, name="Org Alpha", slug="alpha")
    org_b = await insert_org(rls_session, name="Org Beta", slug="beta")

    await set_org_id(rls_session, org_a)

    # Inserting a ticket into org B while scoped to org A is rejected by the
    # policy's WITH CHECK clause; the nested transaction is rolled back so the
    # rest of the test keeps running.
    try:
        async with rls_session.begin_nested():
            await rls_session.execute(
                text(
                    "INSERT INTO tickets (org_id, subject, body) "
                    "VALUES (:oid, 'leak', 'leak')"
                ),
                {"oid": str(org_b)},
            )
            await rls_session.flush()
    except Exception:  # noqa: B017 - any DB error proves the WITH CHECK block
        pass
    else:
        raise AssertionError("cross-org insert was not rejected by RLS")

    # An org-A insert succeeds while scoped to org A.
    await insert_ticket(rls_session, org_id=org_a, subject="ok")


# --------------------------------------------------------------------------- #
# The app's own path: the owner login switches into ``triagedesk_app`` per
# transaction via ``scope_to_org``. These run on the owner connection (which
# bypasses RLS until the switch), and every test rolls back.
# --------------------------------------------------------------------------- #
@pytest.fixture
async def owner_session() -> AsyncIterator[AsyncSession]:
    """The app's login role (member of triagedesk_app). Rolled back after each test."""
    settings = get_settings()
    engine = create_async_engine(
        normalize_url(settings.test_database_url or settings.database_url),
        poolclass=NullPool,
    )
    try:
        async with engine.connect() as conn:
            outer = await conn.begin()
            session = AsyncSession(
                bind=conn,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            )
            try:
                yield session
            finally:
                await session.close()
                await outer.rollback()
    finally:
        await engine.dispose()


async def _seed_two_orgs(session: AsyncSession) -> tuple[UUID, UUID, UUID, UUID]:
    org_a = await insert_org(session, name="Org Alpha", slug="alpha")
    org_b = await insert_org(session, name="Org Beta", slug="beta")
    ticket_a = await insert_ticket(session, org_id=org_a, subject="Alpha ticket")
    ticket_b = await insert_ticket(session, org_id=org_b, subject="Beta ticket")
    return org_a, org_b, ticket_a, ticket_b


async def _ticket_ids(session: AsyncSession) -> set[str]:
    return {str(row[0]) for row in await session.execute(text("SELECT id FROM tickets"))}


async def test_scope_to_org_enforces_rls_for_app_role(owner_session: AsyncSession) -> None:
    """After ``scope_to_org`` the query runs as triagedesk_app and sees only that org."""
    org_a, org_b, ticket_a, ticket_b = await _seed_two_orgs(owner_session)

    await scope_to_org(owner_session, org_a)
    assert await owner_session.scalar(text("SELECT current_user")) == "triagedesk_app"
    assert await _ticket_ids(owner_session) == {str(ticket_a)}

    await scope_to_org(owner_session, org_b)
    assert await _ticket_ids(owner_session) == {str(ticket_b)}


async def test_app_role_without_org_sees_zero_rows(owner_session: AsyncSession) -> None:
    """Unscoped app-role access returns no rows (NULLIF policy), never a cast error."""
    await _seed_two_orgs(owner_session)
    await owner_session.execute(text("SET LOCAL ROLE triagedesk_app"))
    assert await _ticket_ids(owner_session) == set()

    # The state a transaction leaves behind after commit is '' rather than unset.
    await owner_session.execute(text("SET LOCAL app.org_id = ''"))
    assert await _ticket_ids(owner_session) == set()


async def test_scope_to_org_blocks_cross_tenant_insert(owner_session: AsyncSession) -> None:
    """Under the app role, WITH CHECK rejects writing into another org."""
    org_a, org_b, _, _ = await _seed_two_orgs(owner_session)
    await scope_to_org(owner_session, org_a)

    with pytest.raises(DBAPIError):
        async with owner_session.begin_nested():
            await owner_session.execute(
                text("INSERT INTO tickets (org_id, subject, body) VALUES (:oid, 'x', 'x')"),
                {"oid": str(org_b)},
            )


async def test_child_tables_scoped_through_parent_ticket(owner_session: AsyncSession) -> None:
    """ticket_messages and routing_decisions follow their ticket's org (migration 0007)."""
    org_a, _, ticket_a, ticket_b = await _seed_two_orgs(owner_session)
    for ticket in (ticket_a, ticket_b):
        await owner_session.execute(
            text("INSERT INTO ticket_messages (ticket_id, body) VALUES (:t, 'hi')"),
            {"t": str(ticket)},
        )
        await owner_session.execute(
            text("INSERT INTO routing_decisions (ticket_id, model) VALUES (:t, 'fake')"),
            {"t": str(ticket)},
        )

    for table in ("ticket_messages", "routing_decisions"):
        forced = await owner_session.scalar(
            text("SELECT relforcerowsecurity FROM pg_class WHERE relname = :t"), {"t": table}
        )
        assert forced is True, f"{table}: RLS not forced"

    await scope_to_org(owner_session, org_a)
    for table in ("ticket_messages", "routing_decisions"):
        rows = await owner_session.execute(text(f"SELECT ticket_id FROM {table}"))
        assert {str(row[0]) for row in rows} == {str(ticket_a)}, table
