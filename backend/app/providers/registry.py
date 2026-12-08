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
from app.providers.nvidia_embed import NvidiaEmbeddingProvider


@lru_cache(maxsize=1)
def get_decision_provider() -> DecisionProvider:
    settings: Settings = get_settings()
    if settings.decision_provider == "live":
        return GeminiDecisionProvider(settings)
    return FakeDecisionProvider()


@lru_cache(maxsize=1)
def get_embedding_provider() -> EmbeddingProvider:
    settings: Settings = get_settings()
    if settings.embedding_provider == "live":
        return NvidiaEmbeddingProvider(settings)
    return FakeEmbeddingProvider()


@lru_cache(maxsize=1)
def get_generation_provider() -> GenerationProvider:
    settings: Settings = get_settings()
    if settings.generation_provider == "live":
        return AnthropicGenerationProvider(settings)
    return FakeGenerationProvider()
