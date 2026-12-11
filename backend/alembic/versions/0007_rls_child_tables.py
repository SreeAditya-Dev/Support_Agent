"""Extend RLS to ticket_messages and routing_decisions.

Revision ID: 0007_rls_child_tables
Revises: 0006_app_role
Create Date: 2026-12-11

Neither table has an ``org_id`` column, so they are scoped through their parent
ticket: a row is visible only if its ticket is. ``tickets`` is itself under RLS,
so the EXISTS subquery already filters to the current org, and the policy stays
correct even if a future query forgets the app-level ``org_id`` join.

``users`` and ``organizations`` are deliberately left out (see 0005).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0007_rls_child_tables"
down_revision: str | None = "0006_app_role"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, column that references tickets.id)
CHILD_TABLES: tuple[tuple[str, str], ...] = (
    ("ticket_messages", "ticket_id"),
    ("routing_decisions", "ticket_id"),
)


def _using(column: str) -> str:
    return f"EXISTS (SELECT 1 FROM tickets t WHERE t.id = {column})"


def upgrade() -> None:
    for table, column in CHILD_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS org_isolation ON {table}")
        op.execute(
            f"CREATE POLICY org_isolation ON {table} FOR ALL TO PUBLIC "
            f"USING ({_using(column)}) WITH CHECK ({_using(column)})"
        )


def downgrade() -> None:
    for table, _column in CHILD_TABLES:
        op.execute(f"DROP POLICY IF EXISTS org_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
