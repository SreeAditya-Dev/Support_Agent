"""Enable Row Level Security (RLS) for multi-tenant isolation.

Revision ID: 0005_rls
Revises: 0004_multi_agent
Create Date: 2026-12-10

Enables RLS on every org-scoped *business* table and adds an ``org_isolation``
policy that restricts visible rows to ``org_id = current_setting('app.org_id', true)::uuid``.

`organizations` and `users` are intentionally excluded:

* `organizations` has no ``org_id`` column — it *is* the tenant root, so there is
  nothing to scope it by.
* `users` is queried cross-org during login (``find_login_candidates`` scans all
  tenants for an email) and created during registration before any org context
  exists. A restrictive RLS policy on ``users`` would break auth bootstrap.
  Identity rows are already filtered by ``org_id`` in the repository layer.

``FORCE ROW LEVEL SECURITY`` is used so the table-owning application role is also
bound by the policy. Without it the owner bypasses RLS and RLS would be an opt-in
hint rather than a real backstop — which is what the cross-tenant leak test in
``tests/test_rls.py`` asserts at the database level.

PostgreSQL does not support ``CREATE POLICY IF NOT EXISTS``, so each upgrade
``DROP POLICY IF EXISTS`` then recreates the policy — idempotent and safe to
re-run against the already-bootstrapped Neon DB (matching the 0001–0004 idiom).

Downgrade drops the policies and disables RLS.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0005_rls"
down_revision: str | None = "0004_multi_agent"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Tables with an ``org_id`` column that are only written once an org context is
# established (authenticated requests, or registration right after the org row
# exists). ``organizations`` and ``users`` are deliberately excluded (see above).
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
)

_USING = "org_id = current_setting('app.org_id', true)::uuid"

ENABLE: tuple[str, ...] = tuple(
    f"ALTER TABLE IF EXISTS {table} ENABLE ROW LEVEL SECURITY" for table in RLS_TABLES
)

FORCE: tuple[str, ...] = tuple(
    f"ALTER TABLE IF EXISTS {table} FORCE ROW LEVEL SECURITY" for table in RLS_TABLES
)

DROP_POLICIES: tuple[str, ...] = tuple(
    f"DROP POLICY IF EXISTS org_isolation ON {table}" for table in RLS_TABLES
)

CREATE_POLICIES: tuple[str, ...] = tuple(
    f"""
    CREATE POLICY org_isolation ON {table}
        FOR ALL
        TO PUBLIC
        USING ({_USING})
        WITH CHECK ({_USING})
    """
    for table in RLS_TABLES
)

NO_FORCE: tuple[str, ...] = tuple(
    f"ALTER TABLE IF EXISTS {table} NO FORCE ROW LEVEL SECURITY" for table in RLS_TABLES
)

DISABLE: tuple[str, ...] = tuple(
    f"ALTER TABLE IF EXISTS {table} DISABLE ROW LEVEL SECURITY" for table in RLS_TABLES
)


def upgrade() -> None:
    for statement in ENABLE:
        op.execute(statement)
    for statement in FORCE:
        op.execute(statement)
    for statement in DROP_POLICIES:
        op.execute(statement)
    for statement in CREATE_POLICIES:
        op.execute(statement)


def downgrade() -> None:
    for statement in DROP_POLICIES:
        op.execute(statement)
    for statement in NO_FORCE:
        op.execute(statement)
    for statement in DISABLE:
        op.execute(statement)
