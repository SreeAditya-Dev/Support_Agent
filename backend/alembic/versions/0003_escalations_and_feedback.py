"""Add escalations, feedback tables and ticket embedding HNSW index.

Revision ID: 0003_escalations_and_feedback
Revises: 0002_suggestions_and_model_calls
Create Date: 2026-12-09

New tables:
  - escalations  (handoff record per ticket)
  - feedback     (agent accept/edit/reject log)

New index:
  - ix_tickets_embedding_hnsw  ON tickets USING hnsw (embedding vector_cosine_ops)

All DDL uses IF NOT EXISTS so running against the already-bootstrapped Neon DB
is a safe no-op.

Downgrade: drops escalations and feedback (these tables do NOT exist in 0001,
so this revision owns their teardown).  The HNSW index on tickets is NOT
dropped on downgrade -- the column still exists and dropping the index is
irreversible data loss of a computed artifact, not data.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_escalations_and_feedback"
down_revision: str | None = "0002_suggestions_and_model_calls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_TABLES: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS escalations (
        id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id      uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        ticket_id   uuid NOT NULL REFERENCES tickets (id) ON DELETE CASCADE,
        reason      text NOT NULL,
        confidence  real,
        assigned_to uuid REFERENCES users (id) ON DELETE SET NULL,
        sla_due_at  timestamptz,
        created_at  timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS feedback (
        id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id        uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        ticket_id     uuid NOT NULL REFERENCES tickets (id) ON DELETE CASCADE,
        suggestion_id uuid REFERENCES suggestions (id) ON DELETE SET NULL,
        actor_id      uuid REFERENCES users (id) ON DELETE SET NULL,
        action        text NOT NULL,
        reason_code   text,
        comment       text,
        created_at    timestamptz NOT NULL DEFAULT now()
    )
    """,
)

_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS ix_escalations_ticket ON escalations (ticket_id)",
    "CREATE INDEX IF NOT EXISTS ix_escalations_org_created ON escalations (org_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS ix_feedback_ticket ON feedback (ticket_id)",
    "CREATE INDEX IF NOT EXISTS ix_feedback_suggestion ON feedback (suggestion_id)",
    "CREATE INDEX IF NOT EXISTS ix_feedback_org_created ON feedback (org_id, created_at DESC)",
    # HNSW index for ticket deduplication cosine search.
    # m=16, ef_construction=64 matches the KB chunks index parameters.
    """
    CREATE INDEX IF NOT EXISTS ix_tickets_embedding_hnsw
        ON tickets USING hnsw (embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 64)
    """,
)


def upgrade() -> None:
    for statement in _TABLES:
        op.execute(statement)
    for statement in _INDEXES:
        op.execute(statement)


def downgrade() -> None:
    # escalations and feedback were created HERE (not in 0001), so this
    # revision owns their teardown.  The HNSW index is kept: it is a purely
    # computed artifact and removing it without removing the column is not
    # a meaningful rollback.
    op.execute("DROP TABLE IF EXISTS feedback CASCADE")
    op.execute("DROP TABLE IF EXISTS escalations CASCADE")
