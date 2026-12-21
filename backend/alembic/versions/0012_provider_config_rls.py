"""0012 provider config RLS policy fix

Migration 0010 enabled RLS on ``provider_credentials`` and ``model_bindings``
with policies keyed on ``current_setting('app.current_org_id')``, but requests
scope transactions with ``SET LOCAL app.org_id`` (``app/core/db.py``). Every
insert under the non-bypass ``triagedesk_app`` role therefore failed with
``new row violates row-level security policy``. This revision drops the wrong
policies and installs the standard NULL-safe ``org_isolation`` policy used by
the other org-scoped tables, with ``FORCE ROW LEVEL SECURITY`` so the owner is
bound too.

Idempotent, safe to re-run. Revision ID: 0012_provider_config_rls
Revises: 0011_model_calls_metadata
Create Date: 2026-12-18
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0012_provider_config_rls"
down_revision: str | None = "0011_model_calls_metadata"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES: tuple[str, ...] = ("provider_credentials", "model_bindings")
_USING = "org_id = NULLIF(current_setting('app.org_id', true), '')::uuid"
_OLD_USING = "org_id = current_setting('app.current_org_id', TRUE)::uuid"


def upgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP POLICY IF EXISTS {table}_tenant_isolation ON {table}")
        op.execute(f"DROP POLICY IF EXISTS org_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY org_isolation ON {table} FOR ALL TO PUBLIC "
            f"USING ({_USING}) WITH CHECK ({_USING})"
        )


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP POLICY IF EXISTS org_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_tenant_isolation ON {table} "
            f"USING ({_OLD_USING})"
        )
