"""Model resolver service wrapper (plan §8.3).

Thin service-layer wrapper around the module-level resolver functions in
``app.providers.resolver``, exposing them as instance methods for use in
dependency injection and tests.
"""

from __future__ import annotations

from uuid import UUID

from app.providers.resolver import ResolvedModel, bump_config_version, reset_resolver_cache, resolve


class ModelResolver:
    """Resolve model bindings for an org + purpose.

    Wraps :func:`app.providers.resolver.resolve` and
    :func:`app.providers.resolver.bump_config_version` as instance methods.
    """

    async def resolve(
        self,
        org_id: UUID,
        purpose: str,
        db=None,
    ) -> ResolvedModel:
        """Resolve the model binding for ``org_id`` + ``purpose``."""
        return await resolve(db, org_id, purpose)  # type: ignore[arg-type]

    async def bump_config_version(
        self,
        org_id: UUID,
        db=None,
    ) -> int:
        """Bump the org's model_config_version to invalidate resolver cache."""
        return await bump_config_version(db, org_id)  # type: ignore[arg-type]

    def reset_cache(self) -> None:
        """Clear the module-level resolution cache."""
        reset_resolver_cache()
