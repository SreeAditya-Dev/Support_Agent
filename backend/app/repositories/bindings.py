"""Repository for model bindings (org + purpose → credential + model).

A binding declares which model serves a purpose (decision/generation/embedding/groundedness)
and optionally a fallback. The resolver reads these to construct provider calls.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import ModelBinding

if TYPE_CHECKING:
    from collections.abc import Sequence
    from decimal import Decimal


class BindingRepository:
    """CRUD for model bindings."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list_by_org(self, org_id: uuid.UUID) -> Sequence[ModelBinding]:
        """List all bindings for an org."""
        result = await self.db.execute(
            select(ModelBinding)
            .where(ModelBinding.org_id == org_id)
            .order_by(ModelBinding.purpose)
        )
        return result.scalars().all()

    async def get_by_purpose(
        self, org_id: uuid.UUID, purpose: str
    ) -> ModelBinding | None:
        """Fetch the binding for a purpose (unique per org+purpose)."""
        result = await self.db.execute(
            select(ModelBinding).where(
                ModelBinding.org_id == org_id,
                ModelBinding.purpose == purpose,
            )
        )
        return result.scalar_one_or_none()

    async def get_by_id(
        self, binding_id: uuid.UUID, org_id: uuid.UUID
    ) -> ModelBinding | None:
        """Fetch one binding by ID, scoped to org."""
        result = await self.db.execute(
            select(ModelBinding).where(
                ModelBinding.id == binding_id,
                ModelBinding.org_id == org_id,
            )
        )
        return result.scalar_one_or_none()

    async def upsert(
        self,
        *,
        org_id: uuid.UUID,
        purpose: str,
        credential_id: uuid.UUID,
        model_id: str,
        params: dict[str, object] | None = None,
        fallback_credential_id: uuid.UUID | None = None,
        fallback_model_id: str | None = None,
        input_price_per_mtok: Decimal | None = None,
        output_price_per_mtok: Decimal | None = None,
        updated_by: uuid.UUID | None = None,
    ) -> ModelBinding:
        """Create or replace the binding for org + purpose.

        Args:
            org_id: Organization ID
            purpose: One of: decision, generation, embedding, groundedness
            credential_id: Primary provider credential
            model_id: Model identifier (e.g., "gemini-decision-1")
            params: Model-specific parameters (dimensions, temperature, etc.)
            fallback_credential_id: Optional fallback credential
            fallback_model_id: Optional fallback model
            input_price_per_mtok: Override for input cost (None = use pricing.py)
            output_price_per_mtok: Override for output cost
            updated_by: User making the change

        Returns:
            The upserted binding
        """
        existing = await self.get_by_purpose(org_id, purpose)

        if existing:
            # Update existing binding
            existing.credential_id = credential_id
            existing.model_id = model_id
            existing.params = params or {}
            existing.fallback_credential_id = fallback_credential_id
            existing.fallback_model_id = fallback_model_id
            existing.input_price_per_mtok = input_price_per_mtok
            existing.output_price_per_mtok = output_price_per_mtok
            existing.updated_by = updated_by
            existing.updated_at = datetime.now(UTC)
            await self.db.flush()
            return existing

        # Create new binding
        binding = ModelBinding(
            org_id=org_id,
            purpose=purpose,
            credential_id=credential_id,
            model_id=model_id,
            params=params or {},
            fallback_credential_id=fallback_credential_id,
            fallback_model_id=fallback_model_id,
            input_price_per_mtok=input_price_per_mtok,
            output_price_per_mtok=output_price_per_mtok,
            active=True,
            updated_by=updated_by,
        )
        self.db.add(binding)
        await self.db.flush()
        return binding

    async def delete(self, binding: ModelBinding) -> None:
        """Delete a binding (org will fall back to env config)."""
        await self.db.delete(binding)
        await self.db.flush()

    async def set_active(self, binding: ModelBinding, active: bool) -> None:
        """Enable or disable a binding without deleting it."""
        binding.active = active
        binding.updated_at = datetime.now(UTC)
        await self.db.flush()

    async def count_by_credential(
        self, credential_id: uuid.UUID
    ) -> tuple[int, list[str]]:
        """Count bindings referencing a credential and return their purposes.

        Used to enforce ON DELETE RESTRICT: a credential cannot be deleted
        while bindings still reference it.

        Returns:
            (count, [purposes])
        """
        result = await self.db.execute(
            select(ModelBinding.purpose).where(
                (ModelBinding.credential_id == credential_id)
                | (ModelBinding.fallback_credential_id == credential_id)
            )
        )
        purposes = list(result.scalars().all())
        return len(purposes), purposes
