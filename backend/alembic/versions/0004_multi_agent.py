"""Add agent_runs and agent_steps tables for the multi-agent pipeline.

Revision ID: 0004_multi_agent
Revises: 0003_escalations_and_feedback
Create Date: 2026-12-10

New tables:
  - agent_runs   (one execution of the multi-agent pipeline per ticket)
  - agent_steps  (one step per agent within a run)

These tables are already created by ``scripts/init_db.py``, so every statement
uses ``IF NOT EXISTS`` and running against the already-bootstrapped Neon DB is
a safe no-op. This revision exists so a database provisioned via Alembic alone
(without ``init_db.py``) gets the same schema.

Downgrade: drops agent_steps and agent_runs (these tables do NOT exist in
0001-0003, so this revision owns their teardown).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0004_multi_agent"
down_revision: str | None = "0003_escalations_and_feedback"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS agent_runs (
        id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id        uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        ticket_id     uuid NOT NULL REFERENCES tickets (id) ON DELETE CASCADE,
        status        text NOT NULL DEFAULT 'running',
        decision      text,
        team          text,
        confidence    real,
        groundedness  real,
        total_cost_usd numeric(12, 8) NOT NULL DEFAULT 0,
        total_latency_ms integer NOT NULL DEFAULT 0,
        steps_count   integer NOT NULL DEFAULT 0,
        created_at    timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_steps (
        id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id        uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        agent_run_id  uuid NOT NULL REFERENCES agent_runs (id) ON DELETE CASCADE,
        agent_type    text NOT NULL,
        status        text NOT NULL DEFAULT 'completed',
        input_summary text,
        output_summary text,
        cost_usd      numeric(12, 8) NOT NULL DEFAULT 0,
        latency_ms    integer NOT NULL DEFAULT 0,
        created_at    timestamptz NOT NULL DEFAULT now()
    )
    """,
)

_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS ix_agent_runs_ticket ON agent_runs (ticket_id)",
    "CREATE INDEX IF NOT EXISTS ix_agent_runs_org_created ON agent_runs (org_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS ix_agent_steps_run ON agent_steps (agent_run_id)",
    "CREATE INDEX IF NOT EXISTS ix_agent_steps_org_created ON agent_steps (org_id, created_at DESC)",
)


def upgrade() -> None:
    for statement in _TABLES:
        op.execute(statement)
    for statement in _INDEXES:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS agent_steps CASCADE")
    op.execute("DROP TABLE IF EXISTS agent_runs CASCADE")
