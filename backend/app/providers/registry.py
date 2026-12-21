"""Provider factory — resolves the configured adapter once per process."""

from __future__ import annotations

from functools import lru_cache

from app.core.config import Settings, get_settings
from app.providers.anthropic_gen import AnthropicGenerationProvider
from app.providers.base import (
    DecisionProvider,
    EmbeddingProvider,
    GenerationProvider,
)
from app.providers.fake import (
    FakeDecisionProvider,
    FakeEmbeddingProvider,
    FakeGenerationProvider,
)
from app.providers.gemini_decision import GeminiDecisionProvider
from app.providers.mistral_embed import MistralEmbeddingProvider
from app.providers.nvidia_embed import NvidiaEmbeddingProvider
from app.services.pricing import PRICES


@lru_cache(maxsize=1)
def get_decision_provider() -> DecisionProvider:
    settings: Settings = get_settings()
    if settings.decision_provider == "live":
        return GeminiDecisionProvider(
            base_url=settings.gemini_base_url,
            api_key=settings.gemini_api_key,
            model_id=settings.gemini_decision_model,
            price=PRICES.get(settings.gemini_decision_model),
        )
    return FakeDecisionProvider()


@lru_cache(maxsize=1)
def get_embedding_provider() -> EmbeddingProvider:
    settings: Settings = get_settings()
    if settings.embedding_provider == "live" and settings.embedding_vendor == "mistral":
        return MistralEmbeddingProvider(
            base_url=settings.mistral_base_url,
            api_key=settings.mistral_api_key,
            model_id=settings.mistral_embed_model,
            dimensions=settings.embedding_dimensions,
            price=PRICES.get(settings.mistral_embed_model),
        )
    if settings.embedding_provider == "live":
        return NvidiaEmbeddingProvider(
            base_url=settings.nvidia_base_url,
            api_key=settings.nvidia_api_key,
            model_id=settings.nvidia_embed_model,
            dimensions=settings.embedding_dimensions,
            price=PRICES.get(settings.nvidia_embed_model),
        )
    return FakeEmbeddingProvider()


@lru_cache(maxsize=1)
def get_generation_provider() -> GenerationProvider:
    settings: Settings = get_settings()
    if settings.generation_provider == "live":
        return AnthropicGenerationProvider(
            base_url=settings.anthropic_base_url,
            api_key=settings.anthropic_api_key,
            model_id=settings.anthropic_model,
            max_tokens=settings.anthropic_max_output_tokens,
            price=PRICES.get(settings.anthropic_model),
        )
    return FakeGenerationProvider()
