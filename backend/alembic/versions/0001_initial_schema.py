"""Initial schema: tenancy, tickets, knowledge base, AI bookkeeping.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-08

Every statement is `IF NOT EXISTS` / `CREATE OR REPLACE`-safe because this
revision has to run in two very different situations:

* **Fresh database** — creates the three extensions, the 10 tables, and the
  retrieval indexes; the result is identical to running
  `backend/scripts/init_db.py`.
* **Already-bootstrapped database** (the team's Neon instance) — every object
  already exists, so the revision is a no-op and Alembic stamps it. The
  inspector-equivalent guard is Postgres itself (`IF NOT EXISTS`), which is
  stronger than a before/after inspector snapshot: it also tolerates a partially
  applied revision.

Raw DDL is used on purpose: `op.create_table()` would emit its own constraint
and index names, and this revision must match `init_db.py` byte-for-byte so
`alembic check` / autogenerate stays quiet later.

Downgrade drops the ten tables. It is destructive by design (rolled-back
migrations should not leave a half-schema); never run it against a database
with data you care about.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


EXTENSIONS: tuple[str, ...] = (
    "CREATE EXTENSION IF NOT EXISTS vector",
    "CREATE EXTENSION IF NOT EXISTS pg_trgm",
    "CREATE EXTENSION IF NOT EXISTS pgcrypto",
)

TABLES: tuple[str, ...] = (
    # ---------------------------------------------------------------- tenancy
    """
    CREATE TABLE IF NOT EXISTS organizations (
        id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        name          text NOT NULL,
        slug          text NOT NULL UNIQUE,
        plan          text NOT NULL DEFAULT 'self_hosted',
        model_budget_usd numeric(10, 2) NOT NULL DEFAULT 50.00,
        settings      jsonb NOT NULL DEFAULT '{}'::jsonb,
        created_at    timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS users (
        id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id        uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        email         text NOT NULL,
        password_hash text NOT NULL,
        name          text NOT NULL DEFAULT '',
        locale        text NOT NULL DEFAULT 'en',
        role          text NOT NULL DEFAULT 'requester',
        created_at    timestamptz NOT NULL DEFAULT now(),
        UNIQUE (org_id, email)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS teams (
        id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id      uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        name        text NOT NULL,
        description text NOT NULL DEFAULT '',
        keywords    text[] NOT NULL DEFAULT '{}',
        active      boolean NOT NULL DEFAULT true,
        UNIQUE (org_id, name)
    )
    """,
    # ---------------------------------------------------------------- tickets
    """
    CREATE TABLE IF NOT EXISTS tickets (
        id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id         uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        requester_id   uuid REFERENCES users (id) ON DELETE SET NULL,
        subject        text NOT NULL,
        body           text NOT NULL,
        channel        text NOT NULL DEFAULT 'web',
        status         text NOT NULL DEFAULT 'new',
        priority       text,
        team_id        uuid REFERENCES teams (id) ON DELETE SET NULL,
        assignee_id    uuid REFERENCES users (id) ON DELETE SET NULL,
        language       text,
        duplicate_of   uuid REFERENCES tickets (id) ON DELETE SET NULL,
        resolution_type text,
        embedding      vector(1536),
        created_at     timestamptz NOT NULL DEFAULT now(),
        resolved_at    timestamptz
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ticket_messages (
        id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        ticket_id   uuid NOT NULL REFERENCES tickets (id) ON DELETE CASCADE,
        author_id   uuid REFERENCES users (id) ON DELETE SET NULL,
        role        text NOT NULL DEFAULT 'requester',
        body        text NOT NULL,
        is_internal boolean NOT NULL DEFAULT false,
        created_at  timestamptz NOT NULL DEFAULT now()
    )
    """,
    # ------------------------------------------------------------ knowledge base
    """
    CREATE TABLE IF NOT EXISTS kb_documents (
        id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id       uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        title        text NOT NULL,
        source_type  text NOT NULL DEFAULT 'text',
        source_url   text,
        product      text,
        version      text,
        locale       text NOT NULL DEFAULT 'en',
        status       text NOT NULL DEFAULT 'ready',
        content_hash text,
        updated_at   timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS kb_chunks (
        id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id       uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        document_id  uuid NOT NULL REFERENCES kb_documents (id) ON DELETE CASCADE,
        chunk_index  integer NOT NULL,
        content      text NOT NULL,
        section_path text,
        token_count  integer,
        embedding    vector(1536),
        tsv          tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED,
        UNIQUE (document_id, chunk_index)
    )
    """,
    # ---------------------------------------------------------- AI bookkeeping
    """
    CREATE TABLE IF NOT EXISTS routing_decisions (
        id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        ticket_id      uuid NOT NULL REFERENCES tickets (id) ON DELETE CASCADE,
        model          text NOT NULL,
        predicted_team text,
        confidence     real,
        probabilities  jsonb NOT NULL DEFAULT '{}'::jsonb,
        latency_ms     integer,
        cost_usd       numeric(12, 8) NOT NULL DEFAULT 0,
        created_at     timestamptz NOT NULL DEFAULT now()
    )
    """,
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

INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS ix_users_org ON users (org_id)",
    "CREATE INDEX IF NOT EXISTS ix_tickets_org_status_created "
    "ON tickets (org_id, status, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS ix_tickets_org_team ON tickets (org_id, team_id)",
    "CREATE INDEX IF NOT EXISTS ix_ticket_messages_ticket "
    "ON ticket_messages (ticket_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_kb_documents_org ON kb_documents (org_id, status)",
    "CREATE INDEX IF NOT EXISTS ix_kb_chunks_org_doc ON kb_chunks (org_id, document_id)",
    "CREATE INDEX IF NOT EXISTS ix_routing_decisions_ticket ON routing_decisions (ticket_id)",
    "CREATE INDEX IF NOT EXISTS ix_suggestions_ticket ON suggestions (ticket_id)",
    "CREATE INDEX IF NOT EXISTS ix_model_calls_org_created "
    "ON model_calls (org_id, created_at DESC)",
    """
    CREATE INDEX IF NOT EXISTS ix_kb_chunks_embedding
        ON kb_chunks USING hnsw (embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 64)
    """,
    "CREATE INDEX IF NOT EXISTS ix_kb_chunks_tsv ON kb_chunks USING gin (tsv)",
)

# Reverse dependency order for teardown.
DROP_ORDER: tuple[str, ...] = (
    "model_calls",
    "suggestions",
    "routing_decisions",
    "ticket_messages",
    "kb_chunks",
    "kb_documents",
    "tickets",
    "teams",
    "users",
    "organizations",
)


def upgrade() -> None:
    for statement in EXTENSIONS:
        op.execute(statement)
    for statement in TABLES:
        op.execute(statement)
    for statement in INDEXES:
        op.execute(statement)


def downgrade() -> None:
    for table in DROP_ORDER:
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
