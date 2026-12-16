"""Access model: role presets, per-user overrides, agent profiles, suggestion actor.

Revision ID: 0009_access_model
Revises: 0008_departments_scope_audit
Create Date: 2026-12-16

Phase 2 of ``docs/plans/rbac-abac-admin-console.md`` (plan §5 0009). Adds:

* ``role_presets`` — one row per (org, role); seeded at org creation and
  backfilled here for existing orgs. The ``owner`` row is written once and never
  updated by the API; capability validation against the Python catalog happens
  in the service layer.
* ``user_permission_overrides`` — grant/deny exceptions layered on the preset;
  deny wins (policy.resolve_capabilities).
* ``agent_profiles`` — per-user scope + guard profile (all_departments,
  knowledge scope, suggestion acceptance threshold, daily suggestion cap).
* ``suggestions.requested_by`` + index — actor for the daily suggestion cap
  (§7), counted per UTC day from Postgres (no Redis counter).
* ``users.active`` — plan §7 PATCH /admin/users/{id} accepts ``active?``; the
  People screen shows a status column. Inactive users cannot authenticate.

Every statement is idempotent (``IF NOT EXISTS`` / guarded DO blocks) and mirrors
``backend/scripts/init_db.py``, per repo convention.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

from alembic import op

revision: str = "0009_access_model"
down_revision: str | None = "0008_departments_scope_audit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "triagedesk_app"

RLS_TABLES: tuple[str, ...] = (
    "role_presets",
    "user_permission_overrides",
    "agent_profiles",
)

_USING = "org_id = NULLIF(current_setting('app.org_id', true), '')::uuid"

# Keep these lists equal to policy.OWNER_CAPABILITIES / AGENT_CAPABILITIES /
# REQUESTER_CAPABILITIES at the time this migration ships. New orgs seed from
# policy directly; this constant is the existing-org backfill.
DEFAULT_PRESETS: dict[str, tuple[str, ...]] = {
    "owner": (
        "admin:access",
        "admin:audit",
        "admin:departments",
        "admin:models",
        "admin:org",
        "admin:routing",
        "admin:users",
        "analytics:view",
        "analytics:view_org",
        "escalation:create",
        "escalation:manage",
        "kb:delete",
        "kb:ingest",
        "kb:read",
        "kb:read_restricted",
        "suggestion:accept",
        "suggestion:generate",
        "suggestion:reject",
        "ticket:assign",
        "ticket:close",
        "ticket:create",
        "ticket:internal_note",
        "ticket:reply",
        "ticket:reroute",
        "ticket:update",
        "ticket:view",
        "ticket:view_own",
    ),
    "agent": (
        "analytics:view",
        "escalation:create",
        "escalation:manage",
        "kb:ingest",
        "kb:read",
        "suggestion:accept",
        "suggestion:generate",
        "suggestion:reject",
        "ticket:assign",
        "ticket:close",
        "ticket:create",
        "ticket:internal_note",
        "ticket:reply",
        "ticket:reroute",
        "ticket:update",
        "ticket:view",
    ),
    "requester": (
        "ticket:close",
        "ticket:create",
        "ticket:reply",
        "ticket:view_own",
    ),
}

CREATE_ROLE_PRESETS = """
CREATE TABLE IF NOT EXISTS role_presets (
    org_id       uuid NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
    role         text NOT NULL CHECK (role IN ('owner', 'agent', 'requester')),
    capabilities jsonb NOT NULL,
    updated_at   timestamptz NOT NULL DEFAULT now(),
    updated_by   uuid REFERENCES users (id) ON DELETE SET NULL,
    PRIMARY KEY (org_id, role)
)
"""

CREATE_USER_PERMISSION_OVERRIDES = """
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
"""

CREATE_AGENT_PROFILES = """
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
"""


def _preset_json(role: str) -> str:
    return json.dumps(list(DEFAULT_PRESETS[role]))


def _backfill_presets_sql() -> str:
    rows = ",\n".join(
        f"    ('{role}', '{_preset_json(role)}'::jsonb)"
        for role in ("owner", "agent", "requester")
    )
    return f"""
INSERT INTO role_presets (org_id, role, capabilities)
SELECT o.id, v.role, v.capabilities
FROM organizations o
CROSS JOIN (VALUES
{rows}
) AS v(role, capabilities)
ON CONFLICT (org_id, role) DO NOTHING
"""


def upgrade() -> None:
    op.execute(CREATE_ROLE_PRESETS)
    op.execute(CREATE_USER_PERMISSION_OVERRIDES)
    op.execute(CREATE_AGENT_PROFILES)

    op.execute(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS active boolean NOT NULL DEFAULT true"
    )
    op.execute(
        "ALTER TABLE suggestions ADD COLUMN IF NOT EXISTS requested_by uuid NULL "
        "REFERENCES users (id) ON DELETE SET NULL"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS suggestions_org_requested_by_created "
        "ON suggestions (org_id, requested_by, created_at DESC)"
    )

    op.execute(_backfill_presets_sql())

    for table in RLS_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS org_isolation ON {table}")
        op.execute(
            f"CREATE POLICY org_isolation ON {table} FOR ALL TO PUBLIC "
            f"USING ({_USING}) WITH CHECK ({_USING})"
        )

    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    for table in RLS_TABLES:
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {APP_ROLE}")


def downgrade() -> None:
    for table in RLS_TABLES:
        op.execute(f"DROP POLICY IF EXISTS org_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")

    op.execute("DROP INDEX IF EXISTS suggestions_org_requested_by_created")
    op.execute("ALTER TABLE suggestions DROP COLUMN IF EXISTS requested_by")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS active")

    op.execute("DROP TABLE IF EXISTS agent_profiles")
    op.execute("DROP TABLE IF EXISTS user_permission_overrides")
    op.execute("DROP TABLE IF EXISTS role_presets")
