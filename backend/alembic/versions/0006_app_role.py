"""Non-bypass application role + NULL-safe RLS policies.

Revision ID: 0006_app_role
Revises: 0005_rls
Create Date: 2026-12-11

0005 enabled RLS, but the app connects as the owner role, which has BYPASSRLS on
Neon, so the policies never applied. This revision:

* creates ``triagedesk_app`` as NOLOGIN NOBYPASSRLS (no password, nothing in .env).
  Requests switch into it per transaction with ``SET LOCAL ROLE`` (see
  ``app/core/db.py:scope_to_org``), so RLS actually applies to them.
* grants the role DML on the schema, and lets the migrating owner ``SET ROLE`` to it.
* rewrites the ``org_isolation`` policies with ``NULLIF(..., '')``. After a
  transaction ends, ``current_setting('app.org_id', true)`` returns ``''``, not
  NULL; without NULLIF an unscoped non-owner query raises a uuid cast error
  instead of returning zero rows.

Downgrade restores the 0005 policy text, revokes the grants and drops the role.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0006_app_role"
down_revision: str | None = "0005_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "triagedesk_app"

# Same tables as 0005 (org-scoped business tables with RLS enabled).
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

_USING_NULLSAFE = "org_id = NULLIF(current_setting('app.org_id', true), '')::uuid"
_USING_0005 = "org_id = current_setting('app.org_id', true)::uuid"


def _recreate_policies(using: str) -> tuple[str, ...]:
    # One statement per string: asyncpg rejects multi-statement execute().
    statements: list[str] = []
    for table in RLS_TABLES:
        statements.append(f"DROP POLICY IF EXISTS org_isolation ON {table}")
        statements.append(
            f"CREATE POLICY org_isolation ON {table} FOR ALL TO PUBLIC "
            f"USING ({using}) WITH CHECK ({using})"
        )
    return tuple(statements)


CREATE_ROLE = f"""
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        CREATE ROLE {APP_ROLE} NOLOGIN NOBYPASSRLS;
    END IF;
END
$$
"""


def upgrade() -> None:
    op.execute(CREATE_ROLE)
    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}"
    )
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}")
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT USAGE, SELECT ON SEQUENCES TO {APP_ROLE}"
    )
    # PG16+ gives the creator ADMIN on a role but not SET; without SET the
    # migrating owner could not `SET ROLE` into it at request time.
    op.execute(f"GRANT {APP_ROLE} TO CURRENT_USER WITH INHERIT FALSE, SET TRUE")

    for statement in _recreate_policies(_USING_NULLSAFE):
        op.execute(statement)


def downgrade() -> None:
    for statement in _recreate_policies(_USING_0005):
        op.execute(statement)

    op.execute(f"REVOKE {APP_ROLE} FROM CURRENT_USER")
    op.execute(
        f"REVOKE SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public FROM {APP_ROLE}"
    )
    op.execute(f"REVOKE USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public FROM {APP_ROLE}")
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {APP_ROLE}")
    op.execute(
        f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') "
        f"THEN DROP ROLE {APP_ROLE}; END IF; END $$;"
    )
