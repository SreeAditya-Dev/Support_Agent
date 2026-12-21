"""Idempotent schema bootstrap for the TriageDesk Postgres database.

Creates the pgvector + pg_trgm extensions, the P0 core tables, and the retrieval
indexes. Safe to re-run — every statement is `IF NOT EXISTS`.

    backend\\.venv\\Scripts\\python.exe backend\\scripts\\init_db.py

Alembic takes over from here in Week 1; this script exists so the database is
usable (and provably pgvector-capable) before that migration chain is written.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import get_engine, is_pooled_endpoint, normalize_url  # noqa: E402
from app.services import policy  # noqa: E402

_DEFAULT_PRESETS = {
    role: sorted(policy.ROLE_PRESETS[role]) for role in ("owner", "agent", "requester")
}
_PRESET_ROWS = ",\n".join(
    f"    ('{role}', '{json.dumps(caps)}'::jsonb)"
    for role, caps in _DEFAULT_PRESETS.items()
)

EXTENSION_STATEMENTS = [
    "CREATE EXTENSION IF NOT EXISTS vector",
    "CREATE EXTENSION IF NOT EXISTS pg_trgm",
    "CREATE EXTENSION IF NOT EXISTS pgcrypto",
]

SCHEMA_STATEMENTS = [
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
        metadata      jsonb NOT NULL DEFAULT '{}'::jsonb,
        created_at    timestamptz NOT NULL DEFAULT now()
    )
    """,
    # ---------------------------------------------------------------- escalations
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
    # ------------------------------------------------------------------ feedback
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
    # ---------------------------------------------------- departments / auditing
    # Scope hierarchy, deliberately separate from `teams` (which stays the Decision
    # call's routing taxonomy). `department_id IS NULL` means org-wide.
    """
    CREATE TABLE IF NOT EXISTS departments (
        id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id      uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        parent_id   uuid REFERENCES departments (id) ON DELETE RESTRICT,
        name        text NOT NULL,
        slug        text NOT NULL,
        description text NOT NULL DEFAULT '',
        active      boolean NOT NULL DEFAULT true,
        created_at  timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_departments (
        org_id        uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        user_id       uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        department_id uuid NOT NULL REFERENCES departments (id) ON DELETE CASCADE,
        is_lead       boolean NOT NULL DEFAULT false,
        PRIMARY KEY (user_id, department_id)
    )
    """,
    # Append-only for the application role; the REVOKE lives in migration 0008.
    """
    CREATE TABLE IF NOT EXISTS audit_log (
        id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id     uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        actor_id   uuid REFERENCES users (id) ON DELETE SET NULL,
        action     text NOT NULL,
        entity     text NOT NULL,
        entity_id  uuid,
        before     jsonb,
        after      jsonb,
        metadata   jsonb NOT NULL DEFAULT '{}'::jsonb,
        created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    # ------------------------------------------------------- access model (0009)
    """
    CREATE TABLE IF NOT EXISTS role_presets (
        org_id       uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        role         text NOT NULL CHECK (role IN ('owner', 'agent', 'requester')),
        capabilities jsonb NOT NULL,
        updated_at   timestamptz NOT NULL DEFAULT now(),
        updated_by   uuid REFERENCES users (id) ON DELETE SET NULL,
        PRIMARY KEY (org_id, role)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_permission_overrides (
        id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id     uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        user_id    uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        capability text NOT NULL,
        effect     text NOT NULL CHECK (effect IN ('grant', 'deny')),
        created_at timestamptz NOT NULL DEFAULT now(),
        created_by uuid REFERENCES users (id) ON DELETE SET NULL,
        UNIQUE (user_id, capability)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_profiles (
        user_id                     uuid PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
        org_id                      uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
        all_departments             boolean NOT NULL DEFAULT false,
        knowledge_mode              text NOT NULL DEFAULT 'departments'
            CHECK (knowledge_mode IN ('all', 'departments')),
        knowledge_department_ids    uuid[] NOT NULL DEFAULT '{}',
        suggestion_accept_threshold numeric(4, 3) NOT NULL DEFAULT 0.850,
        max_daily_suggestions       integer NULL,
        notes                       text NOT NULL DEFAULT '',
        updated_at                  timestamptz NOT NULL DEFAULT now(),
        updated_by                  uuid REFERENCES users (id) ON DELETE SET NULL
    )
    """,
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS active boolean NOT NULL DEFAULT true",
    "ALTER TABLE suggestions ADD COLUMN IF NOT EXISTS requested_by uuid NULL "
    "REFERENCES users (id) ON DELETE SET NULL",
    "ALTER TABLE model_calls ADD COLUMN IF NOT EXISTS metadata "
    "jsonb NOT NULL DEFAULT '{}'::jsonb",
    # Scope + embedding provenance columns. ADD COLUMN IF NOT EXISTS so this works on
    # an existing database as well as a fresh one (mirrors migration 0008).
    "ALTER TABLE teams ADD COLUMN IF NOT EXISTS department_id uuid "
    "REFERENCES departments (id) ON DELETE SET NULL",
    "ALTER TABLE tickets ADD COLUMN IF NOT EXISTS department_id uuid "
    "REFERENCES departments (id) ON DELETE SET NULL",
    "ALTER TABLE tickets ADD COLUMN IF NOT EXISTS embedding_model text",
    "ALTER TABLE tickets ADD COLUMN IF NOT EXISTS embedding_updated_at timestamptz",
    "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS department_id uuid "
    "REFERENCES departments (id) ON DELETE SET NULL",
    "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS classification text "
    "NOT NULL DEFAULT 'internal'",
    "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS embedding_model text",
    "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS embedding_dimensions integer",
    """
    DO $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = 'kb_documents_classification_check'
        ) THEN
            ALTER TABLE kb_documents
                ADD CONSTRAINT kb_documents_classification_check
                CHECK (classification IN ('public', 'internal', 'restricted'));
        END IF;
    END
    $$
    """,
    # ------------------------------------------------------------------ indexes
    "CREATE INDEX IF NOT EXISTS ix_users_org ON users (org_id)",
    "CREATE INDEX IF NOT EXISTS ix_tickets_org_status_created ON tickets (org_id, status, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS ix_tickets_org_team ON tickets (org_id, team_id)",
    "CREATE INDEX IF NOT EXISTS ix_ticket_messages_ticket ON ticket_messages (ticket_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_kb_documents_org ON kb_documents (org_id, status)",
    "CREATE INDEX IF NOT EXISTS ix_kb_chunks_org_doc ON kb_chunks (org_id, document_id)",
    "CREATE INDEX IF NOT EXISTS ix_routing_decisions_ticket ON routing_decisions (ticket_id)",
    "CREATE INDEX IF NOT EXISTS ix_suggestions_ticket ON suggestions (ticket_id)",
    "CREATE INDEX IF NOT EXISTS ix_model_calls_org_created ON model_calls (org_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS ix_escalations_ticket ON escalations (ticket_id)",
    "CREATE INDEX IF NOT EXISTS ix_escalations_org_created ON escalations (org_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS ix_feedback_ticket ON feedback (ticket_id)",
    "CREATE INDEX IF NOT EXISTS ix_feedback_suggestion ON feedback (suggestion_id)",
    "CREATE INDEX IF NOT EXISTS ix_feedback_org_created ON feedback (org_id, created_at DESC)",
    # departments / membership / audit
    "CREATE UNIQUE INDEX IF NOT EXISTS departments_org_slug ON departments (org_id, slug)",
    "CREATE UNIQUE INDEX IF NOT EXISTS departments_org_parent_name "
    "ON departments (org_id, coalesce(parent_id, '00000000-0000-0000-0000-000000000000'::uuid), "
    "lower(name))",
    "CREATE INDEX IF NOT EXISTS ix_departments_org_parent ON departments (org_id, parent_id)",
    "CREATE INDEX IF NOT EXISTS ix_user_departments_org_user ON user_departments (org_id, user_id)",
    "CREATE INDEX IF NOT EXISTS ix_user_departments_org_dept "
    "ON user_departments (org_id, department_id)",
    "CREATE INDEX IF NOT EXISTS tickets_org_department "
    "ON tickets (org_id, department_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS kb_documents_org_department "
    "ON kb_documents (org_id, department_id, status)",
    "CREATE INDEX IF NOT EXISTS kb_documents_org_embedding_model "
    "ON kb_documents (org_id, embedding_model)",
    "CREATE INDEX IF NOT EXISTS teams_org_department ON teams (org_id, department_id)",
    "CREATE INDEX IF NOT EXISTS audit_log_org_created ON audit_log (org_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS audit_log_org_action ON audit_log (org_id, action)",
    # access model (0009)
    "CREATE INDEX IF NOT EXISTS suggestions_org_requested_by_created "
    "ON suggestions (org_id, requested_by, created_at DESC)",
    # ----------------------------------------------- provider configuration (0010)
    """
    CREATE TABLE IF NOT EXISTS provider_credentials (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
        kind text NOT NULL CHECK (kind IN
            ('google','anthropic','openai','nvidia','azure_openai','openai_compatible','mistral')),
        label text NOT NULL,
        base_url text NULL,
        api_key_ciphertext text NULL,
        api_key_last4 text NULL,
        api_key_fingerprint text NULL,
        key_version smallint NOT NULL DEFAULT 1,
        extra jsonb NOT NULL DEFAULT '{}'::jsonb,
        status text NOT NULL DEFAULT 'unverified'
            CHECK (status IN ('unverified','ok','error','disabled')),
        last_checked_at timestamptz NULL,
        last_error text NULL,
        created_by uuid NULL REFERENCES users(id) ON DELETE SET NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (org_id, kind, label)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS model_bindings (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
        purpose text NOT NULL CHECK (purpose IN ('decision','generation','embedding','groundedness')),
        credential_id uuid NOT NULL REFERENCES provider_credentials(id) ON DELETE RESTRICT,
        model_id text NOT NULL,
        params jsonb NOT NULL DEFAULT '{}'::jsonb,
        fallback_credential_id uuid NULL REFERENCES provider_credentials(id) ON DELETE SET NULL,
        fallback_model_id text NULL,
        input_price_per_mtok numeric(12,6) NULL,
        output_price_per_mtok numeric(12,6) NULL,
        active boolean NOT NULL DEFAULT true,
        updated_by uuid NULL REFERENCES users(id) ON DELETE SET NULL,
        updated_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (org_id, purpose)
    )
    """,
    # One `General` department per org so new teams have a default home. Existing
    # tickets/documents stay NULL (org-wide) rather than being guessed into it.
    """
    INSERT INTO departments (org_id, name, slug)
    SELECT o.id, 'General', 'general'
    FROM organizations o
    WHERE NOT EXISTS (SELECT 1 FROM departments d WHERE d.org_id = o.id)
    """,
    # Default role presets for any org that predates migration 0009.
    f"""
    INSERT INTO role_presets (org_id, role, capabilities)
    SELECT o.id, v.role, v.capabilities
    FROM organizations o
    CROSS JOIN (VALUES
{_PRESET_ROWS}
    ) AS v(role, capabilities)
    ON CONFLICT (org_id, role) DO NOTHING
    """,
    # Mirror of migration 0013: widen the kind CHECK on databases created before `mistral`.
    "ALTER TABLE provider_credentials DROP CONSTRAINT IF EXISTS provider_credentials_kind_check",
    """
    ALTER TABLE provider_credentials ADD CONSTRAINT provider_credentials_kind_check
        CHECK (kind IN ('google','anthropic','openai','nvidia','azure_openai','openai_compatible','mistral'))
    """,
    # retrieval: HNSW for vectors, GIN for full-text
    """
    CREATE INDEX IF NOT EXISTS ix_kb_chunks_embedding
        ON kb_chunks USING hnsw (embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 64)
    """,
    "CREATE INDEX IF NOT EXISTS ix_kb_chunks_tsv ON kb_chunks USING gin (tsv)",
    # ticket dedupe: HNSW cosine search over ticket embeddings
    """
    CREATE INDEX IF NOT EXISTS ix_tickets_embedding_hnsw
        ON tickets USING hnsw (embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 64)
    """,
]

EXPECTED_TABLES = [
    "organizations",
    "users",
    "teams",
    "tickets",
    "ticket_messages",
    "kb_documents",
    "kb_chunks",
    "routing_decisions",
    "suggestions",
    "model_calls",
    "escalations",
    "feedback",
    "departments",
    "user_departments",
    "audit_log",
    "role_presets",
    "user_permission_overrides",
    "agent_profiles",
    "provider_credentials",
    "model_bindings",
]


async def main() -> int:
    settings = get_settings()
    url = normalize_url(settings.database_url)

    print(f"target   : {url.host}/{url.database} (user={url.username})")
    print(f"driver   : {url.drivername}")
    print(f"pooled   : {is_pooled_endpoint(url)}")
    print()

    engine = get_engine()
    try:
        async with engine.begin() as connection:
            server = (await connection.execute(text("SELECT version()"))).scalar_one()
            print(f"postgres : {str(server).split(' on ')[0]}")

            for statement in EXTENSION_STATEMENTS:
                await connection.execute(text(statement))
            extensions = (
                await connection.execute(
                    text(
                        "SELECT extname, extversion FROM pg_extension "
                        "WHERE extname IN ('vector', 'pg_trgm', 'pgcrypto') ORDER BY extname"
                    )
                )
            ).all()
            for name, version in extensions:
                print(f"extension: {name} {version}")

            for statement in SCHEMA_STATEMENTS:
                await connection.execute(text(statement))

            present = {
                row[0]
                for row in (
                    await connection.execute(
                        text(
                            "SELECT tablename FROM pg_tables "
                            "WHERE schemaname = 'public' ORDER BY tablename"
                        )
                    )
                ).all()
            }

        missing = [table for table in EXPECTED_TABLES if table not in present]
        print()
        print(f"tables   : {len(EXPECTED_TABLES) - len(missing)}/{len(EXPECTED_TABLES)} present")
        if missing:
            print(f"MISSING  : {', '.join(missing)}")
            return 1

        print("INIT_OK")
        return 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
