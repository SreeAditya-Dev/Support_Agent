"""0013 allow the `mistral` provider kind

Migration 0010 created ``provider_credentials.kind`` with an inline CHECK that
lists the six original kinds, so inserting a Mistral credential violates the
constraint. This revision replaces it with the same list plus ``mistral``.

Widening a CHECK never invalidates existing rows. Idempotent (drop-if-exists then
add), safe to re-run, and ``downgrade`` leaves the wider constraint in place: narrowing
it would fail the moment a Mistral credential exists.

Revision ID: 0013_provider_kind_mistral
Revises: 0012_provider_config_rls
Create Date: 2026-12-21
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0013_provider_kind_mistral"
down_revision: str | None = "0012_provider_config_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONSTRAINT = "provider_credentials_kind_check"
_KINDS = "('google','anthropic','openai','nvidia','azure_openai','openai_compatible','mistral')"


def upgrade() -> None:
    op.execute(f"ALTER TABLE provider_credentials DROP CONSTRAINT IF EXISTS {_CONSTRAINT}")
    op.execute(
        f"ALTER TABLE provider_credentials ADD CONSTRAINT {_CONSTRAINT} "
        f"CHECK (kind IN {_KINDS})"
    )


def downgrade() -> None:
    # Intentionally a no-op: see the module docstring.
    pass
