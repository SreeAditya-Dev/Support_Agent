"""0010 provider configuration

Provider credentials, model bindings, and cost overrides.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-16
"""

from typing import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0010_provider_configuration"
down_revision: str | None = "0009_access_model"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create provider_credentials and model_bindings tables."""
    # Provider credentials with encrypted API keys
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS provider_credentials (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            kind text NOT NULL CHECK (kind IN
                ('google','anthropic','openai','nvidia','azure_openai','openai_compatible')),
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
        """
    )

    # Model bindings per purpose
    op.execute(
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
        """
    )

    # Enable RLS on new tables
    op.execute("ALTER TABLE provider_credentials ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE model_bindings ENABLE ROW LEVEL SECURITY")

    # RLS policies: standard org_id tenant isolation
    op.execute(
        """
        CREATE POLICY provider_credentials_tenant_isolation ON provider_credentials
        USING (org_id = current_setting('app.current_org_id', TRUE)::uuid)
        """
    )
    op.execute(
        """
        CREATE POLICY model_bindings_tenant_isolation ON model_bindings
        USING (org_id = current_setting('app.current_org_id', TRUE)::uuid)
        """
    )

    # Grant to triagedesk_app role
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON provider_credentials TO triagedesk_app"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON model_bindings TO triagedesk_app"
    )

    # Add model_config_version to organizations.settings (JSONB)
    # This is a logical column; physically it's inside settings JSONB
    # Bump it on every credential/binding write; resolver cache includes it
    # No ALTER needed; settings defaults to '{}' and we'll set it on first write


def downgrade() -> None:
    """Drop provider configuration tables."""
    # Drop in reverse dependency order
    op.execute("DROP TABLE IF EXISTS model_bindings CASCADE")
    op.execute("DROP TABLE IF EXISTS provider_credentials CASCADE")
