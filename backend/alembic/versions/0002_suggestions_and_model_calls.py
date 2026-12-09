"""Model Suggestion and ModelCall ORM stubs for already-existing tables.

Revision ID: 0002_suggestions_and_model_calls
Revises: 0001_initial_schema
Create Date: 2026-12-09

Both ``suggestions`` and ``model_calls`` were created by 0001_initial_schema
(raw DDL with ``IF NOT EXISTS``), so the live Neon database already has them.
This revision exists so that:

* Alembic's revision chain is complete — ``alembic upgrade head`` no longer
  complains about an unmigrated head.
* A **fresh** database that only runs Alembic (not ``init_db.py``) gets both
  tables without an extra step.

Every DDL statement uses ``IF NOT EXISTS`` / ``OR REPLACE``, matching the idiom
established in 0001.  Running this migration against the already-bootstrapped
Neon DB is a safe no-op.

Downgrade is intentionally a no-op here: the tables were created by
0001_initial_schema and their teardown belongs there (``downgrade()`` in 0001
already drops them with ``IF EXISTS CASCADE``).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002_suggestions_and_model_calls"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Both tables were already created by 0001; these statements are safe no-ops on
# the live Neon database thanks to ``IF NOT EXISTS``.
_TABLES: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS suggestions (
        id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        ticket_id      uuid NOT NULL REFERENCES tickets (id) ON DELETE CASCADE,
        org_id         uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        answer         text,
        citations      jsonb NOT NULL DEFAULT '[]'::jsonb,
        confidence     real,
        groundedness   real,
        model          text,
        status         text NOT NULL DEFAULT 'pending',
        edited_answer  text,
        accepted_by    uuid REFERENCES users (id) ON DELETE SET NULL,
        created_at     timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS model_calls (
        id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id        uuid REFERENCES organizations (id) ON DELETE CASCADE,
        ticket_id     uuid REFERENCES tickets (id) ON DELETE SET NULL,
        purpose       text NOT NULL,
        provider      text NOT NULL,
        model         text NOT NULL,
        input_tokens  integer NOT NULL DEFAULT 0,
        output_tokens integer NOT NULL DEFAULT 0,
        cached_tokens integer NOT NULL DEFAULT 0,
        cost_usd      numeric(12, 8) NOT NULL DEFAULT 0,
        latency_ms    integer,
        created_at    timestamptz NOT NULL DEFAULT now()
    )
    """,
)

_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS ix_suggestions_ticket ON suggestions (ticket_id)",
    "CREATE INDEX IF NOT EXISTS ix_model_calls_org_created "
    "ON model_calls (org_id, created_at DESC)",
)


def upgrade() -> None:
    for statement in _TABLES:
        op.execute(statement)
    for statement in _INDEXES:
        op.execute(statement)


def downgrade() -> None:
    # Intentional no-op: these tables were originally created by
    # 0001_initial_schema; their teardown is in that migration's downgrade().
    pass
