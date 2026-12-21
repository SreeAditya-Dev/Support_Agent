"""Construct stateless provider adapters per call from a :class:`ResolvedModel`.

Plan §8.3: adapters are constructed per call from ``ResolvedModel`` (cheap)
and are stateless. Native adapters remain for Google decision, Anthropic
generation and NVIDIA embeddings (env path); :class:`OpenAICompatibleProvider`
implements decision/generation/embedding for OpenAI, NVIDIA, Azure OpenAI and
any custom OpenAI-compatible endpoint.
"""

from __future__ import annotations

from app.providers.anthropic_gen import AnthropicGenerationProvider
from app.providers.base import (
    DecisionProvider,
    EmbeddingProvider,
    GenerationProvider,
    ProviderContractError,
)
from app.providers.fake import (
    FakeDecisionProvider,
    FakeEmbeddingProvider,
    FakeGenerationProvider,
)
from app.providers.gemini_decision import GeminiDecisionProvider
from app.providers.mistral_embed import MistralEmbeddingProvider
from app.providers.nvidia_embed import NvidiaEmbeddingProvider
from app.providers.openai_compatible import OpenAICompatibleProvider
from app.providers.resolver import ResolvedModel

_GENERIC_KINDS = frozenset({"openai", "nvidia", "azure_openai", "openai_compatible", "mistral"})


def _openai_like(resolved: ResolvedModel) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        kind=resolved.kind,
        model_id=resolved.model_id,
        base_url=resolved.base_url,
        api_key=resolved.api_key,
        params=resolved.params,
        extra=resolved.extra,
        price=resolved.price,
    )


def decision_provider_for(resolved: ResolvedModel) -> DecisionProvider:
    """Build a provider implementing ``decide()`` for the resolved model."""
    if resolved.source == "fake" or resolved.kind == "fake":
        return FakeDecisionProvider()
    if resolved.kind == "google":
        return GeminiDecisionProvider(
            base_url=resolved.base_url,
            api_key=resolved.api_key,
            model_id=resolved.model_id,
            price=resolved.price,
        )
    if resolved.kind in _GENERIC_KINDS:
        return _openai_like(resolved)
    raise ProviderContractError(
        f"No decision adapter for provider kind {resolved.kind!r}"
    )


def generation_provider_for(resolved: ResolvedModel) -> GenerationProvider:
    """Build a provider implementing ``answer()`` for the resolved model."""
    if resolved.source == "fake" or resolved.kind == "fake":
        return FakeGenerationProvider()
    if resolved.kind == "anthropic":
        max_tokens = resolved.params.get("max_tokens", 1024)
        try:
            max_tokens_int = int(max_tokens)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            max_tokens_int = 1024
        return AnthropicGenerationProvider(
            base_url=resolved.base_url,
            api_key=resolved.api_key,
            model_id=resolved.model_id,
            max_tokens=max_tokens_int,
            price=resolved.price,
        )
    if resolved.kind in _GENERIC_KINDS:
        return _openai_like(resolved)
    raise ProviderContractError(
        f"No generation adapter for provider kind {resolved.kind!r}"
    )


def embedding_provider_for(resolved: ResolvedModel) -> EmbeddingProvider:
    """Build a provider implementing ``embed()`` for the resolved model."""
    if resolved.source == "fake" or resolved.kind == "fake":
        return FakeEmbeddingProvider()
    if resolved.kind == "mistral":
        # Native adapter: pads mistral-embed's 1024 dims to the 1536-wide index.
        return MistralEmbeddingProvider(
            base_url=resolved.base_url,
            api_key=resolved.api_key,
            model_id=resolved.model_id,
            price=resolved.price,
        )
    if resolved.kind == "nvidia" and resolved.source == "env":
        return NvidiaEmbeddingProvider(
            base_url=resolved.base_url,
            api_key=resolved.api_key,
            model_id=resolved.model_id,
            price=resolved.price,
        )
    if resolved.kind in _GENERIC_KINDS:
        return _openai_like(resolved)
    raise ProviderContractError(
        f"No embedding adapter for provider kind {resolved.kind!r}"
    )


def as_protocol[T](adapter: object, protocol: type[T]) -> T:
    """Narrow an adapter for type-checkers (runtime is duck-typed by design)."""
    if not isinstance(adapter, protocol):  # pragma: no cover - structural guard
        raise ProviderContractError("Provider adapter does not implement the role protocol")
    return adapter
