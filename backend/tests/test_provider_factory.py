"""Factory, calibration and per-binding price wiring for provider adapters.

The Phase 3 factory constructs adapters per call from a ``ResolvedModel``.
Before this suite existed, the live path was only exercised by the full-stack
smoke script: the factory passed keyword args the native adapters did not
accept, ``ResolvedModel`` had no ``calibrated`` flag, and the OpenAI-compatible
adapter ignored the binding price override.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.providers.anthropic_gen import AnthropicGenerationProvider
from app.providers.base import DecisionQuestion, ProviderContractError
from app.providers.factory import (
    decision_provider_for,
    embedding_provider_for,
    generation_provider_for,
)
from app.providers.fake import (
    FakeDecisionProvider,
    FakeEmbeddingProvider,
    FakeGenerationProvider,
)
from app.providers.gemini_decision import GeminiDecisionProvider
from app.providers.nvidia_embed import NvidiaEmbeddingProvider
from app.providers.openai_compatible import OpenAICompatibleProvider
from app.providers.resolver import ResolvedModel, _is_calibrated
from app.services.pricing import ModelPrice


def _resolved(**overrides: Any) -> ResolvedModel:
    values: dict[str, Any] = {
        "kind": "google",
        "base_url": "https://example.test/v1beta",
        "api_key": "test-key",
        "model_id": "gemini-decision-1",
        "params": {},
        "credential_id": None,
        "price": ModelPrice(input_per_mtok=0.3, output_per_mtok=0.0),
        "source": "db",
    }
    values.update(overrides)
    return ResolvedModel(**values)


def test_factory_builds_google_decision_adapter() -> None:
    provider = decision_provider_for(_resolved())
    assert isinstance(provider, GeminiDecisionProvider)
    assert provider._base_url == "https://example.test/v1beta"
    assert provider._api_key == "test-key"
    assert provider._model_id == "gemini-decision-1"
    assert provider._price is not None


def test_factory_builds_anthropic_generation_adapter_with_params() -> None:
    provider = generation_provider_for(
        _resolved(
            kind="anthropic",
            base_url="https://api.anthropic.com",
            model_id="claude-haiku-5-5",
            params={"max_tokens": 512},
        )
    )
    assert isinstance(provider, AnthropicGenerationProvider)
    assert provider._max_tokens == 512


def test_factory_builds_native_nvidia_embedding_only_for_env_path() -> None:
    env_provider = embedding_provider_for(
        _resolved(
            kind="nvidia",
            base_url="https://integrate.api.nvidia.com/v1",
            model_id="nvidia/nemotron-3.5-embed-8b",
            source="env",
        )
    )
    assert isinstance(env_provider, NvidiaEmbeddingProvider)

    db_provider = embedding_provider_for(
        _resolved(
            kind="nvidia",
            base_url="https://integrate.api.nvidia.com/v1",
            model_id="nvidia/nemotron-3.5-embed-8b",
            source="db",
        )
    )
    assert isinstance(db_provider, OpenAICompatibleProvider)


def test_factory_builds_openai_compatible_for_generic_kinds() -> None:
    decision = decision_provider_for(
        _resolved(kind="openai_compatible", model_id="my-chat")
    )
    assert isinstance(decision, OpenAICompatibleProvider)
    assert decision.kind == "openai_compatible"
    assert decision.model == "my-chat"

    generation = generation_provider_for(_resolved(kind="openai", model_id="gpt-x"))
    assert isinstance(generation, OpenAICompatibleProvider)

    embedding = embedding_provider_for(_resolved(kind="azure_openai", model_id="emb"))
    assert isinstance(embedding, OpenAICompatibleProvider)


def test_factory_uses_fake_adapters_for_fake_source() -> None:
    fake = _resolved(kind="fake", source="fake", api_key="", base_url="")
    assert isinstance(decision_provider_for(fake), FakeDecisionProvider)
    assert isinstance(generation_provider_for(fake), FakeGenerationProvider)
    assert isinstance(embedding_provider_for(fake), FakeEmbeddingProvider)


def test_factory_rejects_unsupported_kind_per_purpose() -> None:
    with pytest.raises(ProviderContractError):
        generation_provider_for(_resolved(kind="google"))
    with pytest.raises(ProviderContractError):
        decision_provider_for(_resolved(kind="anthropic"))


def test_calibrated_flag_is_true_only_for_native_google_decisions() -> None:
    assert _is_calibrated("decision", "google") is True
    assert _is_calibrated("groundedness", "google") is True
    assert _is_calibrated("decision", "openai") is False
    assert _is_calibrated("decision", "openai_compatible") is False
    assert _is_calibrated("groundedness", "anthropic") is False
    assert _is_calibrated("generation", "openai") is True
    assert _is_calibrated("embedding", "nvidia") is True


class _FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.status_code = 200
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._payload


class _FakeAsyncClient:
    captured: list[dict[str, Any]] = []
    response_payload: dict[str, Any] = {}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.timeout = kwargs.get("timeout")

    async def __aenter__(self) -> _FakeAsyncClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def post(
        self, url: str, *, json: dict[str, Any], headers: dict[str, str]
    ) -> _FakeResponse:
        self.__class__.captured.append(
            {"url": url, "json": json, "headers": headers}
        )
        return _FakeResponse(self.__class__.response_payload)


@pytest.mark.asyncio
async def test_openai_compatible_decide_is_uncalibrated_and_priced_by_binding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.providers.openai_compatible as module

    _FakeAsyncClient.captured = []
    _FakeAsyncClient.response_payload = {
        "choices": [
            {
                "message": {
                    "content": (
                        '{"team": {"choice": "billing", "confidence": 0.9, '
                        '"probabilities": {"billing": 0.9}}}'
                    )
                }
            }
        ],
        "usage": {"prompt_tokens": 1_000, "completion_tokens": 0},
    }
    monkeypatch.setattr(module.httpx, "AsyncClient", _FakeAsyncClient)

    provider = OpenAICompatibleProvider(
        kind="openai_compatible",
        model_id="my-proxy-chat-model",
        base_url="https://proxy.test/v1",
        api_key="test-key",
        params={"temperature": 0.1},
        price=ModelPrice(input_per_mtok=2.0, output_per_mtok=1.0),
    )
    result = await provider.decide(
        text_parts=["Subject: Charged twice", "Two charges on my invoice"],
        questions=[
            DecisionQuestion(
                key="team",
                type="choice",
                instructions="Pick the team",
                criteria=["billing", "other"],
            )
        ],
    )

    assert result.calibrated is False
    assert result.answers["team"].choice == "billing"
    assert result.cost_usd == pytest.approx(0.002)
    request = _FakeAsyncClient.captured[0]
    assert request["url"] == "https://proxy.test/v1/chat/completions"
    assert request["json"]["temperature"] == 0.1
    assert request["json"]["model"] == "my-proxy-chat-model"
