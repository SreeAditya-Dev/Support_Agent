"""Departments, ABAC scope columns, membership and audit log.

Revision ID: 0008_departments_scope_audit
Revises: 0007_rls_child_tables
Create Date: 2026-12-16

Phase 1 of ``docs/plans/rbac-abac-admin-console.md``. Adds the department tree
(a separate hierarchy from ``teams``, which stays the Decision call's routing
taxonomy), the scope columns the repositories filter on, per-user department
membership, and an append-only audit log.

Design notes:

* ``department_id IS NULL`` means **org-wide**. Existing ``tickets`` and
  ``kb_documents`` rows are left NULL rather than guessed into ``General``, so
  nothing that is visible today disappears.
* ``General`` is seeded for every org that has no department, so the admin UI has
  somewhere to point new teams at.
* Embedding provenance (``embedding_model`` / ``embedding_dimensions``) rides
  along because a vector is only comparable with vectors from the same model
  (plan §8.5); Phase 3's reindex panel reads these columns.
* ``audit_log`` is append-only for the application role: RLS plus a REVOKE of
  UPDATE/DELETE, so a compromised request path cannot rewrite history.

Every statement is idempotent (``IF NOT EXISTS`` / guarded DO blocks) and mirrors
``backend/scripts/init_db.py``, per repo convention.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0008_departments_scope_audit"
down_revision: str | None = "0007_rls_child_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "triagedesk_app"

# Tables that carry org_id and therefore get the standard org_isolation policy.
RLS_TABLES: tuple[str, ...] = ("departments", "user_departments", "audit_log")

_USING = "org_id = NULLIF(current_setting('app.org_id', true), '')::uuid"

CREATE_DEPARTMENTS = """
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
"""

CREATE_USER_DEPARTMENTS = """
CREATE TABLE IF NOT EXISTS user_departments (
    org_id        uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    user_id       uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES departments (id) ON DELETE CASCADE,
    is_lead       boolean NOT NULL DEFAULT false,
    PRIMARY KEY (user_id, department_id)
)
"""

CREATE_AUDIT_LOG = """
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
"""

# (table, column, ddl) — everything ADD COLUMN IF NOT EXISTS.
SCOPE_COLUMNS: tuple[tuple[str, str, str], ...] = (
    (
        "teams",
        "department_id",
        "ALTER TABLE teams ADD COLUMN IF NOT EXISTS department_id uuid "
        "REFERENCES departments (id) ON DELETE SET NULL",
    ),
    (
        "tickets",
        "department_id",
        "ALTER TABLE tickets ADD COLUMN IF NOT EXISTS department_id uuid "
        "REFERENCES departments (id) ON DELETE SET NULL",
    ),
    (
        "kb_documents",
        "department_id",
        "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS department_id uuid "
        "REFERENCES departments (id) ON DELETE SET NULL",
    ),
    (
        "kb_documents",
        "classification",
        "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS classification text "
        "NOT NULL DEFAULT 'internal'",
    ),
    (
        "kb_documents",
        "embedding_model",
        "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS embedding_model text",
    ),
    (
        "kb_documents",
        "embedding_dimensions",
        "ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS embedding_dimensions integer",
    ),
    (
        "tickets",
        "embedding_model",
        "ALTER TABLE tickets ADD COLUMN IF NOT EXISTS embedding_model text",
    ),
    (
        "tickets",
        "embedding_updated_at",
        "ALTER TABLE tickets ADD COLUMN IF NOT EXISTS embedding_updated_at timestamptz",
    ),
)

CLASSIFICATION_CHECK = """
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
"""

INDEXES: tuple[str, ...] = (
    "CREATE UNIQUE INDEX IF NOT EXISTS departments_org_slug ON departments (org_id, slug)",
    "CREATE UNIQUE INDEX IF NOT EXISTS departments_org_parent_name "
    "ON departments (org_id, coalesce(parent_id, '00000000-0000-0000-0000-000000000000'::uuid), "
    "lower(name))",
    "CREATE INDEX IF NOT EXISTS ix_departments_org_parent ON departments (org_id, parent_id)",
    "CREATE INDEX IF NOT EXISTS ix_user_departments_org_user ON user_departments (org_id, user_id)",
    "CREATE INDEX IF NOT EXISTS ix_user_departments_org_dept ON user_departments (org_id, department_id)",
    "CREATE INDEX IF NOT EXISTS tickets_org_department "
    "ON tickets (org_id, department_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS kb_documents_org_department "
    "ON kb_documents (org_id, department_id, status)",
    "CREATE INDEX IF NOT EXISTS kb_documents_org_embedding_model "
    "ON kb_documents (org_id, embedding_model)",
    "CREATE INDEX IF NOT EXISTS teams_org_department ON teams (org_id, department_id)",
    "CREATE INDEX IF NOT EXISTS audit_log_org_created ON audit_log (org_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS audit_log_org_action ON audit_log (org_id, action)",
)

# One `General` department per org, so new teams have a default home and the admin
# tree is never empty. Existing rows stay untouched (see module docstring).
BACKFILL_DEPARTMENTS = """
INSERT INTO departments (org_id, name, slug)
SELECT o.id, 'General', 'general'
FROM organizations o
WHERE NOT EXISTS (SELECT 1 FROM departments d WHERE d.org_id = o.id)
"""


def upgrade() -> None:
    op.execute(CREATE_DEPARTMENTS)
    op.execute(CREATE_USER_DEPARTMENTS)
    op.execute(CREATE_AUDIT_LOG)

    for _table, _column, ddl in SCOPE_COLUMNS:
        op.execute(ddl)
    op.execute(CLASSIFICATION_CHECK)

    for statement in INDEXES:
        op.execute(statement)

    op.execute(BACKFILL_DEPARTMENTS)

    for table in RLS_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS org_isolation ON {table}")
        op.execute(
            f"CREATE POLICY org_isolation ON {table} FOR ALL TO PUBLIC "
            f"USING ({_USING}) WITH CHECK ({_USING})"
        )

    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON departments TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON user_departments TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT ON audit_log TO {APP_ROLE}")
    # Append-only: the application role may never rewrite or erase history.
    op.execute(f"REVOKE UPDATE, DELETE ON audit_log FROM {APP_ROLE}")


def downgrade() -> None:
    for table in RLS_TABLES:
        op.execute(f"DROP POLICY IF EXISTS org_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")

    for statement in (
        "DROP INDEX IF EXISTS audit_log_org_action",
        "DROP INDEX IF EXISTS audit_log_org_created",
        "DROP INDEX IF EXISTS teams_org_department",
        "DROP INDEX IF EXISTS kb_documents_org_embedding_model",
        "DROP INDEX IF EXISTS kb_documents_org_department",
        "DROP INDEX IF EXISTS tickets_org_department",
        "DROP INDEX IF EXISTS ix_user_departments_org_dept",
        "DROP INDEX IF EXISTS ix_user_departments_org_user",
        "DROP INDEX IF EXISTS ix_departments_org_parent",
        "DROP INDEX IF EXISTS departments_org_parent_name",
        "DROP INDEX IF EXISTS departments_org_slug",
    ):
        op.execute(statement)

    op.execute("ALTER TABLE kb_documents DROP CONSTRAINT IF EXISTS kb_documents_classification_check")
    for table, column, _ddl in reversed(SCOPE_COLUMNS):
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS {column}")

    op.execute("DROP TABLE IF EXISTS audit_log")
    op.execute("DROP TABLE IF EXISTS user_departments")
    op.execute("DROP TABLE IF EXISTS departments")
