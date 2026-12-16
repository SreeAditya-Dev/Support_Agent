"""Model binding resolver: DB → env → fake.

Resolves `(org_id, purpose)` to a `ResolvedModel` with provider credentials,
model ID, parameters, and optional fallback. The resolver checks:

1. DB binding (active, credential not disabled)
2. Env config (current behavior via registry.py)
3. Fake provider (always available)

Cache: in-process dict keyed by `(org_id, purpose, model_config_version)`, TTL 60 s.
Every credential/binding write bumps `org.settings.model_config_version`.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.domain.models import ModelBinding, Organization, ProviderCredential
from app.repositories.credentials import CredentialRepository
from app.services.pricing import PRICES, ModelPrice

if TYPE_CHECKING:
    pass


Purpose = Literal["decision", "generation", "embedding", "groundedness"]


@dataclass(frozen=True, slots=True)
class ResolvedModel:
    """A fully resolved model binding with decrypted credentials."""

    kind: str  # google, anthropic, openai, nvidia, azure_openai, openai_compatible
    base_url: str
    api_key: str
    model_id: str
    params: dict[str, object]
    credential_id: uuid.UUID | None  # None for env/fake
    price: ModelPrice | None  # per-binding override, else pricing.py, else None
    source: Literal["db", "env", "fake"]
    fallback: ResolvedModel | None = None  # one level only, no chains


class ProviderUnavailableError(Exception):
    """Raised when the primary binding fails and no fallback exists."""

    pass


class ModelResolver:
    """Resolves model bindings with caching."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self._cache: dict[tuple[uuid.UUID, Purpose, int], tuple[ResolvedModel, float]] = {}
        self._ttl_seconds = 60

    async def resolve(self, org_id: uuid.UUID, purpose: Purpose) -> ResolvedModel:
        """Resolve the model for org + purpose.

        Returns:
            ResolvedModel with optional fallback
        """
        # Read model_config_version from org.settings
        config_version = await self._get_config_version(org_id)
        cache_key = (org_id, purpose, config_version)

        # Check cache
        if cache_key in self._cache:
            cached, timestamp = self._cache[cache_key]
            if time.time() - timestamp < self._ttl_seconds:
                return cached

        # Resolve fresh
        resolved = await self._resolve_fresh(org_id, purpose)

        # Cache it
        self._cache[cache_key] = (resolved, time.time())
        return resolved

    async def _get_config_version(self, org_id: uuid.UUID) -> int:
        """Read model_config_version from org.settings JSONB."""
        result = await self.db.execute(
            select(Organization.settings).where(Organization.id == org_id)
        )
        settings = result.scalar_one()
        return settings.get("model_config_version", 0)

    async def _resolve_fresh(self, org_id: uuid.UUID, purpose: Purpose) -> ResolvedModel:
        """Resolve without cache: DB → env → fake."""
        # Try DB binding
        result = await self.db.execute(
            select(ModelBinding).where(
                ModelBinding.org_id == org_id,
                ModelBinding.purpose == purpose,
                ModelBinding.active == True,  # noqa: E712
            )
        )
        binding = result.scalar_one_or_none()

        if binding:
            credential = await self._load_credential(binding.credential_id, org_id)
            if credential and credential.status != "disabled":
                primary = await self._binding_to_resolved(binding, credential, org_id)

                # Resolve fallback if present
                fallback = None
                if binding.fallback_credential_id and binding.fallback_model_id:
                    fb_cred = await self._load_credential(
                        binding.fallback_credential_id, org_id
                    )
                    if fb_cred and fb_cred.status != "disabled":
                        fb_binding_data = {
                            "credential_id": binding.fallback_credential_id,
                            "model_id": binding.fallback_model_id,
                            "params": {},
                            "fallback_credential_id": None,
                            "fallback_model_id": None,
                            "input_price_per_mtok": None,
                            "output_price_per_mtok": None,
                        }
                        fallback = await self._binding_to_resolved(
                            type("obj", (), fb_binding_data)(),
                            fb_cred,
                            org_id,
                        )

                return ResolvedModel(
                    kind=primary.kind,
                    base_url=primary.base_url,
                    api_key=primary.api_key,
                    model_id=primary.model_id,
                    params=primary.params,
                    credential_id=primary.credential_id,
                    price=primary.price,
                    source=primary.source,
                    fallback=fallback,
                )

        # Fall back to env config
        env_resolved = await self._resolve_from_env(purpose)
        if env_resolved:
            return env_resolved

        # Last resort: fake
        return self._resolve_fake(purpose)

    async def _load_credential(
        self, credential_id: uuid.UUID, org_id: uuid.UUID
    ) -> ProviderCredential | None:
        """Load a credential by ID, scoped to org."""
        result = await self.db.execute(
            select(ProviderCredential).where(
                ProviderCredential.id == credential_id,
                ProviderCredential.org_id == org_id,
            )
        )
        return result.scalar_one_or_none()

    async def _binding_to_resolved(
        self,
        binding: ModelBinding,
        credential: ProviderCredential,
        org_id: uuid.UUID,
    ) -> ResolvedModel:
        """Convert a DB binding + credential to ResolvedModel."""
        # Decrypt API key
        repo = CredentialRepository(self.db)
        api_key = await repo.decrypt_key(credential) or ""

        # Determine price: binding override > pricing.py > None
        price = None
        if binding.input_price_per_mtok is not None:
            price = ModelPrice(
                input_per_mtok=float(binding.input_price_per_mtok),
                output_per_mtok=float(binding.output_price_per_mtok or 0),
            )
        elif binding.model_id in PRICES:
            price = PRICES[binding.model_id]

        return ResolvedModel(
            kind=credential.kind,
            base_url=credential.base_url or self._default_base_url(credential.kind),
            api_key=api_key,
            model_id=binding.model_id,
            params=binding.params,
            credential_id=credential.id,
            price=price,
            source="db",
        )

    def _default_base_url(self, kind: str) -> str:
        """Default base URL per provider kind."""
        defaults = {
            "google": "https://generativelanguage.googleapis.com/v1beta",
            "anthropic": "https://api.anthropic.com",
            "openai": "https://api.openai.com/v1",
            "nvidia": "https://integrate.api.nvidia.com/v1",
            "azure_openai": "",  # requires custom base_url
            "openai_compatible": "",  # requires custom base_url
        }
        return defaults.get(kind, "")

    async def _resolve_from_env(self, purpose: Purpose) -> ResolvedModel | None:
        """Resolve from environment config (current registry.py behavior)."""
        settings = get_settings()

        if purpose == "decision":
            if settings.decision_provider == "live":
                price = PRICES.get(settings.gemini_decision_model)
                return ResolvedModel(
                    kind="google",
                    base_url=settings.gemini_base_url,
                    api_key=settings.gemini_api_key,
                    model_id=settings.gemini_decision_model,
                    params={},
                    credential_id=None,
                    price=price,
                    source="env",
                )

        elif purpose == "generation":
            if settings.generation_provider == "live":
                price = PRICES.get(settings.anthropic_model)
                return ResolvedModel(
                    kind="anthropic",
                    base_url=settings.anthropic_base_url,
                    api_key=settings.anthropic_api_key,
                    model_id=settings.anthropic_model,
                    params={"max_tokens": settings.anthropic_max_output_tokens},
                    credential_id=None,
                    price=price,
                    source="env",
                )

        elif purpose == "embedding":
            if settings.embedding_provider == "live":
                price = PRICES.get(settings.nvidia_embed_model)
                return ResolvedModel(
                    kind="nvidia",
                    base_url=settings.nvidia_base_url,
                    api_key=settings.nvidia_api_key,
                    model_id=settings.nvidia_embed_model,
                    params={},
                    credential_id=None,
                    price=price,
                    source="env",
                )

        elif purpose == "groundedness" and settings.decision_provider == "live":
            # Groundedness uses the same decision provider
            price = PRICES.get(settings.gemini_decision_model)
            return ResolvedModel(
                    kind="google",
                    base_url=settings.gemini_base_url,
                    api_key=settings.gemini_api_key,
                    model_id=settings.gemini_decision_model,
                    params={},
                    credential_id=None,
                    price=price,
                    source="env",
                )

        return None

    def _resolve_fake(self, purpose: Purpose) -> ResolvedModel:
        """Always-available fake provider."""
        return ResolvedModel(
            kind="fake",
            base_url="",
            api_key="",
            model_id=f"fake-{purpose}",
            params={},
            credential_id=None,
            price=None,
            source="fake",
        )

    async def bump_config_version(self, org_id: uuid.UUID) -> None:
        """Increment model_config_version to invalidate all resolver caches.

        Called after any credential or binding write.
        """
        result = await self.db.execute(
            select(Organization).where(Organization.id == org_id)
        )
        org = result.scalar_one()

        settings = org.settings or {}
        current_version = settings.get("model_config_version", 0)
        settings["model_config_version"] = current_version + 1
        org.settings = settings

        # Mark as modified for SQLAlchemy to detect JSONB change
        from sqlalchemy.orm.attributes import flag_modified

        flag_modified(org, "settings")

        await self.db.flush()
