"""0011 model_calls metadata

Adds the ``metadata`` JSONB column to ``model_calls`` that the ORM model has
mapped since 0010 (plan §8.3: ``fallback_from`` provenance on fallback calls).
0010 only created the provider tables; the live ledger write failed with
`column "metadata" of relation "model_calls" does not exist` until this ran.

Mirrors ``backend/scripts/init_db.py`` (repo convention). Idempotent.

Revision ID: 0011_model_calls_metadata
Revises: 0010_provider_configuration
Create Date: 2026-12-18
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0011_model_calls_metadata"
down_revision: str | None = "0010_provider_configuration"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE model_calls ADD COLUMN IF NOT EXISTS metadata "
        "jsonb NOT NULL DEFAULT '{}'::jsonb"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE model_calls DROP COLUMN IF EXISTS metadata")
