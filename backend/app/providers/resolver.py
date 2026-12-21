"""Model binding resolver: DB, else env, else fake (plan §8.3).

Resolves ``(org_id, purpose)`` to a :class:`ResolvedModel` carrying the provider
kind, base URL, decrypted API key, model id, parameters, credential id, price
override and an optional one-level fallback.

Order:
1. DB binding for the org+purpose. If one is ``active`` it is the only source: when it
   cannot be used (credential deleted, disabled, or its key unreadable) resolution
   raises :class:`ModelBindingError`. It never silently switches to another provider,
   which would spend on an unconfigured account (and, for embeddings, mix vector spaces).
2. An org with no active binding never gets a live ``.env`` provider or key: when the
   ``*_PROVIDER`` switch is ``live`` resolution raises :class:`ModelBindingError` ("not
   configured"). Keys and models come from the database only.
3. The offline fake provider, when the switch is ``fake`` (tests, demos).

Callers with no database session (scripts, benchmarks) still resolve from ``.env``.

Cache: module-level dict keyed by ``(org_id, purpose, model_config_version)``
with a 60 s TTL. Every credential/binding write bumps the org's
``settings.model_config_version`` via :func:`bump_config_version`, so a new
write is visible immediately in this process and within a minute in workers.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import get_settings
from app.core.crypto import CryptoError, decrypt
from app.domain.models import ModelBinding, Organization, ProviderCredential
from app.providers.base import ModelBindingError, ProviderUnavailableError
from app.providers.gemini_decision import is_native_decision_model
from app.services.pricing import PRICES, ModelPrice, binding_price

logger = logging.getLogger(__name__)

Purpose = Literal["decision", "generation", "embedding", "groundedness"]

DEFAULT_BASE_URLS: dict[str, str] = {
    "google": "https://generativelanguage.googleapis.com/v1beta",
    "anthropic": "https://api.anthropic.com",
    "openai": "https://api.openai.com/v1",
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "mistral": "https://api.mistral.ai/v1",
    "azure_openai": "",
    "openai_compatible": "",
}

CACHE_TTL_SECONDS = 60.0
_MAX_CACHE_ENTRIES = 512


@dataclass(frozen=True, slots=True)
class ResolvedModel:
    """A fully resolved model binding with decrypted credentials."""

    kind: str
    base_url: str
    api_key: str
    model_id: str
    params: dict[str, object]
    credential_id: UUID | None
    price: ModelPrice | None
    source: Literal["db", "env", "fake"]
    fallback: ResolvedModel | None = None
    # Credential capability flags (plan §5 0010, §8.4). Kept separate from the
    # binding's `params`; empty for env/fake.
    extra: dict[str, object] = field(default_factory=dict)
    # Plan §8.6: native Decisions API (Google) is calibrated; JSON-mode chat
    # models are not and must be capped at the `review` band.
    calibrated: bool = True


# Cache: (org_id, purpose, config_version) -> (resolved, monotonic timestamp)
_cache: dict[tuple[UUID, Purpose, int], tuple[ResolvedModel, float]] = {}


def reset_resolver_cache() -> None:
    """Clear the module-level resolution cache (tests, config reloads)."""
    _cache.clear()


def _cache_get(key: tuple[UUID, Purpose, int]) -> ResolvedModel | None:
    entry = _cache.get(key)
    if entry is None:
        return None
    resolved, stored_at = entry
    if time.monotonic() - stored_at > CACHE_TTL_SECONDS:
        _cache.pop(key, None)
        return None
    return resolved


def _cache_put(key: tuple[UUID, Purpose, int], resolved: ResolvedModel) -> None:
    if len(_cache) >= _MAX_CACHE_ENTRIES:
        now = time.monotonic()
        expired = [k for k, (_, ts) in _cache.items() if now - ts > CACHE_TTL_SECONDS]
        for stale in expired:
            _cache.pop(stale, None)
        if len(_cache) >= _MAX_CACHE_ENTRIES:
            _cache.clear()
    _cache[key] = (resolved, time.monotonic())


async def _config_version(db: AsyncSession, org_id: UUID) -> int:
    result = await db.execute(
        select(Organization.settings).where(Organization.id == org_id)
    )
    settings = result.scalar_one_or_none()
    if not settings:
        return 0
    try:
        return int(settings.get("model_config_version", 0))
    except (TypeError, ValueError):
        return 0


async def bump_config_version(db: AsyncSession, org_id: UUID) -> int:
    """Increment ``org.settings.model_config_version`` after a config write."""
    result = await db.execute(
        select(Organization).where(Organization.id == org_id)
    )
    org = result.scalar_one_or_none()
    if org is None:
        return 0
    settings = dict(org.settings or {})
    try:
        current = int(settings.get("model_config_version", 0))
    except (TypeError, ValueError):
        current = 0
    settings["model_config_version"] = current + 1
    org.settings = settings
    flag_modified(org, "settings")
    await db.flush()
    return current + 1


async def resolve(
    db: AsyncSession | None,
    org_id: UUID | None,
    purpose: Purpose,
) -> ResolvedModel:
    """Resolve the model binding for ``org_id`` + ``purpose``.

    ``db``/``org_id`` may be ``None`` for callers running outside a DB request
    (unit tests, bootstrap): resolution then skips the DB step and uses
    env -> fake. Production callers always pass both.
    """
    if db is None or org_id is None:
        env = _resolve_from_env(purpose)
        return env if env is not None else _resolve_fake(purpose)

    version = await _config_version(db, org_id)
    cache_key = (org_id, purpose, version)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    resolved = await _resolve_fresh(db, org_id, purpose)
    _cache_put(cache_key, resolved)
    return resolved


async def _resolve_fresh(
    db: AsyncSession, org_id: UUID, purpose: Purpose
) -> ResolvedModel:
    result = await db.execute(
        select(ModelBinding).where(
            ModelBinding.org_id == org_id,
            ModelBinding.purpose == purpose,
            ModelBinding.active.is_(True),
        )
    )
    binding = result.scalar_one_or_none()
    if binding is not None:
        credential = await _load_credential(db, binding.credential_id, org_id)
        reason = _unusable_reason(credential)
        primary = (
            _binding_to_resolved(binding, credential)
            if reason is None and credential is not None
            else None
        )
        if primary is None:
            raise ModelBindingError(
                f"The {purpose} model ({binding.model_id}) is not available: "
                f"{reason or _UNREADABLE_KEY}. Ask an owner to fix it in Admin > Models."
            )
        fallback = await _resolve_fallback(db, binding, org_id)
        if fallback is not None:
            primary = ResolvedModel(
                kind=primary.kind,
                base_url=primary.base_url,
                api_key=primary.api_key,
                model_id=primary.model_id,
                params=primary.params,
                credential_id=primary.credential_id,
                price=primary.price,
                source=primary.source,
                fallback=fallback,
                extra=primary.extra,
                calibrated=primary.calibrated,
            )
        return primary

    if _env_is_live(purpose):
        raise ModelBindingError(
            f"No {purpose} model is configured for this organization. "
            "Ask an owner to add one in Admin > Models."
        )
    return _resolve_fake(purpose)


def _env_is_live(purpose: Purpose) -> bool:
    settings = get_settings()
    if purpose in ("decision", "groundedness"):
        return settings.decision_provider == "live"
    if purpose == "generation":
        return settings.generation_provider == "live"
    return settings.embedding_provider == "live"


async def _load_credential(
    db: AsyncSession, credential_id: UUID, org_id: UUID
) -> ProviderCredential | None:
    result = await db.execute(
        select(ProviderCredential).where(
            ProviderCredential.id == credential_id,
            ProviderCredential.org_id == org_id,
        )
    )
    return result.scalar_one_or_none()


def _decrypt_credential(credential: ProviderCredential) -> tuple[str, bool]:
    """Return ``(api_key, ok)``; never log key material."""
    if not credential.api_key_ciphertext:
        return "", True
    try:
        return decrypt(credential.api_key_ciphertext, credential.key_version), True
    except CryptoError:
        logger.warning(
            "credential %s could not be decrypted (key_version=%s); "
            "treating binding as unavailable",
            credential.id,
            credential.key_version,
        )
        return "", False


_UNREADABLE_KEY = "its saved API key cannot be read, so the key must be entered again"


def _unusable_reason(credential: ProviderCredential | None) -> str | None:
    """Why a binding's credential cannot serve calls, or ``None`` when it can."""
    if credential is None:
        return "its provider credential was deleted"
    if credential.status == "disabled":
        return "its provider credential is disabled"
    if credential.api_key_ciphertext and not _decrypt_credential(credential)[1]:
        return _UNREADABLE_KEY
    return None


async def binding_problems(db: AsyncSession, org_id: UUID) -> list[dict[str, str]]:
    """Active bindings that cannot work right now, for the owner's login notice.

    Local checks only (no network call): a missing, disabled or unreadable credential, or a
    credential whose last connection test failed.
    """
    bindings = (
        await db.execute(
            select(ModelBinding).where(
                ModelBinding.org_id == org_id, ModelBinding.active.is_(True)
            )
        )
    ).scalars()
    problems: list[dict[str, str]] = []
    bound: set[str] = set()
    for binding in bindings:
        bound.add(str(binding.purpose))
        credential = await _load_credential(db, binding.credential_id, org_id)
        reason = _unusable_reason(credential)
        if reason is None and credential is not None and credential.status == "error":
            reason = (
                "its last connection test failed: "
                f"{(credential.last_error or 'unknown error')[:160]}"
            )
        if reason is not None:
            problems.append(
                {
                    "purpose": str(binding.purpose),
                    "model_id": binding.model_id,
                    "provider": credential.label if credential is not None else "",
                    "reason": reason,
                }
            )
    for purpose in ("decision", "generation", "embedding", "groundedness"):
        if purpose not in bound and _env_is_live(purpose):  # type: ignore[arg-type]
            problems.append(
                {
                    "purpose": purpose,
                    "model_id": "-",
                    "provider": "",
                    "reason": "no model is configured, so requests for it fail",
                }
            )
    return problems


def _is_calibrated(purpose: object, kind: str, model_id: str | None = None) -> bool:
    """Only the native Gemini Decisions models are calibrated (plan §8.6).

    A regular Gemini model (``gemini-2.5-flash``) answers through ``generateContent`` and
    only reports probabilities, so it is *not* calibrated. With no ``model_id`` the vendor
    alone decides, which keeps the old call shape working.
    """
    purpose_value = getattr(purpose, "value", purpose)
    if str(purpose_value) in ("decision", "groundedness"):
        return kind == "google" and (model_id is None or is_native_decision_model(model_id))
    return True


def _binding_to_resolved(
    binding: ModelBinding, credential: ProviderCredential
) -> ResolvedModel | None:
    api_key, ok = _decrypt_credential(credential)
    if not ok:
        return None
    kind = credential.kind
    base_url = credential.base_url or DEFAULT_BASE_URLS.get(kind, "")
    price = binding_price(
        binding.model_id,
        input_price_per_mtok=binding.input_price_per_mtok,
        output_price_per_mtok=binding.output_price_per_mtok,
    )
    return ResolvedModel(
        kind=kind,
        base_url=base_url.rstrip("/"),
        api_key=api_key,
        model_id=binding.model_id,
        params=dict(binding.params or {}),
        credential_id=credential.id,
        price=price,
        source="db",
        fallback=None,
        extra=dict(credential.extra or {}),
        calibrated=_is_calibrated(binding.purpose, kind, binding.model_id),
    )


async def _resolve_fallback(
    db: AsyncSession, binding: ModelBinding, org_id: UUID
) -> ResolvedModel | None:
    """Resolve the binding's fallback credential+model; one level only."""
    if not binding.fallback_credential_id or not binding.fallback_model_id:
        return None
    credential = await _load_credential(db, binding.fallback_credential_id, org_id)
    if credential is None or credential.status == "disabled":
        return None
    api_key, ok = _decrypt_credential(credential)
    if not ok:
        return None
    kind = credential.kind
    return ResolvedModel(
        kind=kind,
        base_url=(credential.base_url or DEFAULT_BASE_URLS.get(kind, "")).rstrip("/"),
        api_key=api_key,
        model_id=binding.fallback_model_id,
        params={},
        credential_id=credential.id,
        price=PRICES.get(binding.fallback_model_id),
        source="db",
        fallback=None,
        extra=dict(credential.extra or {}),
        calibrated=_is_calibrated(binding.purpose, kind, binding.fallback_model_id),
    )


def _resolve_from_env(purpose: Purpose) -> ResolvedModel | None:
    settings = get_settings()
    if purpose in ("decision", "groundedness") and settings.decision_provider == "live":
        model = settings.gemini_decision_model
        return ResolvedModel(
            kind="google",
            base_url=settings.gemini_base_url.rstrip("/"),
            api_key=settings.gemini_api_key,
            model_id=model,
            params={},
            credential_id=None,
            price=PRICES.get(model),
            source="env",
            calibrated=is_native_decision_model(model),
        )
    if purpose == "generation" and settings.generation_provider == "live":
        model = settings.anthropic_model
        return ResolvedModel(
            kind="anthropic",
            base_url=settings.anthropic_base_url.rstrip("/"),
            api_key=settings.anthropic_api_key,
            model_id=model,
            params={"max_tokens": settings.anthropic_max_output_tokens},
            credential_id=None,
            price=PRICES.get(model),
            source="env",
        )
    if purpose == "embedding" and settings.embedding_provider == "live":
        if settings.embedding_vendor == "mistral":
            model = settings.mistral_embed_model
            return ResolvedModel(
                kind="mistral",
                base_url=settings.mistral_base_url.rstrip("/"),
                api_key=settings.mistral_api_key,
                model_id=model,
                params={},
                credential_id=None,
                price=PRICES.get(model),
                source="env",
            )
        model = settings.nvidia_embed_model
        return ResolvedModel(
            kind="nvidia",
            base_url=settings.nvidia_base_url.rstrip("/"),
            api_key=settings.nvidia_api_key,
            model_id=model,
            params={},
            credential_id=None,
            price=PRICES.get(model),
            source="env",
            extra={"supports_input_type": True},
        )
    return None


def _resolve_fake(purpose: Purpose) -> ResolvedModel:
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


async def call_with_fallback[T](
    primary: ResolvedModel,
    call: Callable[[ResolvedModel], Awaitable[T]],
) -> tuple[T, ResolvedModel, dict[str, object]]:
    """Run ``call`` against ``primary``; on unavailable use ``primary.fallback``.

    Returns ``(result, model_that_ran, metadata)`` where ``metadata`` carries
    ``{"fallback_from": primary.model_id}`` when the fallback served the call.
    Contract errors are not retried on the fallback: a parse failure on a
    primary decision model must route to the generation fallback / human queue
    (plan §8.6), not silently switch provider.
    """
    try:
        result = await call(primary)
        return result, primary, {}
    except ProviderUnavailableError:
        if primary.fallback is None:
            raise
        logger.warning(
            "binding fallback: %s -> %s", primary.model_id, primary.fallback.model_id
        )
        result = await call(primary.fallback)
        return result, primary.fallback, {"fallback_from": primary.model_id}
