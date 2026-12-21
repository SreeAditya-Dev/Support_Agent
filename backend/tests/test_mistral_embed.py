"""Mistral embeddings: padding, batching, retries, errors, wiring and the 503 handler.

Offline: every HTTP call is answered by ``httpx.MockTransport``.
"""

from __future__ import annotations

import asyncio
import math
import re
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.domain.schemas import ProviderKind
from app.providers import openai_compatible
from app.providers.base import (
    EmbeddingContractError,
    ProviderUnavailableError,
)
from app.providers.factory import (
    decision_provider_for,
    embedding_provider_for,
    generation_provider_for,
)
from app.providers.mistral_embed import MistralEmbeddingProvider
from app.providers.openai_compatible import OpenAICompatibleProvider
from app.providers.resolver import ResolvedModel, _resolve_from_env

SECRET = "test-key-do-not-leak-1f2e3d"
NATIVE_DIMS = 1024


def _vector(seed: int, dims: int = NATIVE_DIMS) -> list[float]:
    return [math.sin(seed + i * 0.01) for i in range(dims)]


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def _provider(handler, **kwargs) -> MistralEmbeddingProvider:  # type: ignore[no-untyped-def]
    return MistralEmbeddingProvider(
        base_url="https://api.mistral.ai/v1",
        api_key=SECRET,
        model_id="mistral-embed",
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def _echo(request: httpx.Request) -> httpx.Response:
    """One native-width vector per input, in reverse `index` order, 7 tokens each."""
    import json

    inputs = json.loads(request.read())["input"]
    data = [{"index": i, "embedding": _vector(hash(t) % 1000)} for i, t in enumerate(inputs)]
    return httpx.Response(
        200, json={"data": list(reversed(data)), "usage": {"prompt_tokens": 7 * len(inputs)}}
    )


# --------------------------------------------------------------------------- #
# padding
# --------------------------------------------------------------------------- #

async def test_vectors_are_padded_to_the_index_width() -> None:
    result = await _provider(_echo).embed(["hello"], input_type="query")
    [vector] = result.vectors
    assert len(vector) == 1536
    assert vector[NATIVE_DIMS:] == [0.0] * (1536 - NATIVE_DIMS)
    assert result.model == "mistral-embed"


async def test_padding_preserves_cosine_similarity_exactly() -> None:
    """Zero padding must not change ranking: the HNSW index uses cosine distance."""
    native_a, native_b = _vector(1), _vector(2)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [{"index": 0, "embedding": native_a}, {"index": 1, "embedding": native_b}],
                "usage": {"prompt_tokens": 2},
            },
        )

    padded_a, padded_b = (await _provider(handler).embed(["a", "b"])).vectors
    assert _cosine(padded_a, padded_b) == pytest.approx(_cosine(native_a, native_b), abs=1e-12)


async def test_a_model_wider_than_the_index_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"data": [{"index": 0, "embedding": _vector(1, 2048)}], "usage": {}}
        )

    with pytest.raises(EmbeddingContractError, match="2048 dimensions"):
        await _provider(handler).embed(["x"])


async def test_a_short_response_is_a_contract_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [], "usage": {}})

    with pytest.raises(EmbeddingContractError, match="0 embeddings for 1 inputs"):
        await _provider(handler).embed(["x"])


# --------------------------------------------------------------------------- #
# batching, usage, cost
# --------------------------------------------------------------------------- #

async def test_large_inputs_are_sent_in_slices_and_keep_their_order() -> None:
    import json

    sizes: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sizes.append(len(json.loads(request.read())["input"]))
        return _echo(request)

    texts = [f"chunk {i}" for i in range(40)]
    result = await _provider(handler, batch_size=16).embed(texts)

    assert sizes == [16, 16, 8]
    assert len(result.vectors) == 40
    # `_echo` answers in reverse `index` order; the adapter must put them back.
    expected_first = _vector(hash("chunk 0") % 1000) + [0.0] * (1536 - NATIVE_DIMS)
    assert result.vectors[0] == expected_first


async def test_tokens_are_summed_and_priced() -> None:
    result = await _provider(_echo, batch_size=16).embed([f"t{i}" for i in range(20)])
    assert result.input_tokens == 7 * 20
    assert result.cost_usd == pytest.approx(7 * 20 * 0.10 / 1_000_000)


async def test_empty_input_makes_no_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("no request expected")

    result = await _provider(handler).embed([])
    assert result.vectors == [] and result.cost_usd == 0.0


# --------------------------------------------------------------------------- #
# failures
# --------------------------------------------------------------------------- #

@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waits: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    return waits


async def test_rate_limits_are_retried_honouring_retry_after(no_sleep: list[float]) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"retry-after": "3"}, json={"message": "slow down"})
        return _echo(request)

    result = await _provider(handler).embed(["hello"])
    assert calls["n"] == 2 and len(result.vectors) == 1
    assert no_sleep == [3.0]


async def test_a_persistent_failure_is_provider_unavailable_without_the_key(
    no_sleep: list[float],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "Unauthorized"})

    with pytest.raises(ProviderUnavailableError, match="HTTP 401: Unauthorized") as caught:
        await _provider(handler).embed(["hello"])
    assert SECRET not in str(caught.value)
    assert no_sleep == []  # 401 is not retryable


async def test_transport_errors_are_provider_unavailable(no_sleep: list[float]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    with pytest.raises(ProviderUnavailableError, match="ConnectError"):
        await _provider(handler, max_retries=1).embed(["hello"])
    assert len(no_sleep) == 1


async def test_a_missing_key_fails_before_any_request() -> None:
    provider = MistralEmbeddingProvider(
        base_url="https://api.mistral.ai/v1", api_key="", model_id="mistral-embed"
    )
    with pytest.raises(ProviderUnavailableError, match="not configured"):
        await provider.embed(["hello"])


async def test_the_key_is_sent_as_a_bearer_token_and_not_in_the_body() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["body"] = request.read().decode()
        return _echo(request)

    await _provider(handler).embed(["hello"])
    assert seen["auth"] == f"Bearer {SECRET}"
    assert SECRET not in seen["body"]


# --------------------------------------------------------------------------- #
# wiring
# --------------------------------------------------------------------------- #

def _resolved(kind: str, source: str = "db") -> ResolvedModel:
    return ResolvedModel(
        kind=kind,
        base_url="https://api.mistral.ai/v1",
        api_key=SECRET,
        model_id="mistral-embed",
        params={},
        credential_id=None,
        price=None,
        source=source,  # type: ignore[arg-type]
    )


def test_the_factory_builds_the_padding_adapter_for_mistral_embeddings() -> None:
    assert isinstance(embedding_provider_for(_resolved("mistral")), MistralEmbeddingProvider)
    assert isinstance(embedding_provider_for(_resolved("mistral", "env")), MistralEmbeddingProvider)


def test_mistral_chat_models_use_the_openai_compatible_adapter() -> None:
    assert isinstance(decision_provider_for(_resolved("mistral")), OpenAICompatibleProvider)
    assert isinstance(generation_provider_for(_resolved("mistral")), OpenAICompatibleProvider)


def test_env_selects_mistral_when_the_vendor_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBEDDING_PROVIDER", "live")
    monkeypatch.setenv("EMBEDDING_VENDOR", "mistral")
    monkeypatch.setenv("MISTRAL_API_KEY", SECRET)
    get_settings.cache_clear()
    try:
        resolved = _resolve_from_env("embedding")
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    assert resolved is not None
    assert resolved.kind == "mistral"
    assert (resolved.model_id, resolved.source) == ("mistral-embed", "env")
    assert resolved.price is not None and resolved.price.input_per_mtok == 0.10


def test_env_default_vendor_stays_nvidia(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBEDDING_PROVIDER", "live")
    # Set it explicitly: the root .env may point at mistral, and real env vars beat .env.
    monkeypatch.setenv("EMBEDDING_VENDOR", "nvidia")
    get_settings.cache_clear()
    try:
        resolved = _resolve_from_env("embedding")
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    assert resolved is not None and resolved.kind == "nvidia"


def test_every_provider_kind_is_allowed_by_the_database_constraint() -> None:
    """The CHECK in init_db.py / migration 0013 must list exactly the enum's values."""
    backend = Path(__file__).resolve().parents[1]
    for path in (
        backend / "scripts" / "init_db.py",
        backend / "alembic" / "versions" / "0013_provider_kind_mistral.py",
    ):
        listed = {
            kind
            for group in re.findall(r"\(('google'[^)]*)\)", path.read_text(encoding="utf-8"))
            for kind in re.findall(r"'(\w+)'", group)
        }
        assert listed == {kind.value for kind in ProviderKind}, path.name


# --------------------------------------------------------------------------- #
# provider outages surface as 503, not a CORS-masking 500
# --------------------------------------------------------------------------- #

async def test_openai_compatible_embedding_errors_are_provider_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_client = httpx.AsyncClient

    def failing(**kwargs: object) -> httpx.AsyncClient:
        kwargs.pop("transport", None)
        return real_client(
            transport=httpx.MockTransport(lambda request: httpx.Response(400, json={})), **kwargs
        )

    monkeypatch.setattr(openai_compatible.httpx, "AsyncClient", failing)
    provider = OpenAICompatibleProvider(
        base_url="https://example.test/v1", api_key=SECRET, model_id="emb"
    )
    with pytest.raises(ProviderUnavailableError, match="HTTP 400"):
        await provider.embed(["hello"])


def test_a_provider_outage_is_a_503_with_cors_headers() -> None:
    from app.main import app

    async def boom() -> None:
        raise ProviderUnavailableError("Mistral embeddings returned HTTP 503: internal detail")

    app.add_api_route("/__provider_down", boom, methods=["GET"], include_in_schema=False)
    try:
        response = TestClient(app).get(
            "/__provider_down", headers={"Origin": get_settings().web_origin}
        )
    finally:
        app.router.routes[:] = [
            r for r in app.router.routes if getattr(r, "path", "") != "/__provider_down"
        ]

    assert response.status_code == 503
    assert response.json() == {
        "detail": "A model provider is unavailable right now. Try again shortly."
    }
    assert "internal detail" not in response.text
    assert response.headers["access-control-allow-origin"] == get_settings().web_origin


# --------------------------------------------------------------------------- #
# reindex after switching models
# --------------------------------------------------------------------------- #

async def test_reindex_records_the_model_and_dimensions_on_the_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.services import ingestion

    document = SimpleNamespace(embedding_model=None, embedding_dimensions=None, status="ready")
    chunks = [SimpleNamespace(content="alpha beta", embedding=None, token_count=0)]
    monkeypatch.setattr(ingestion.kb_repo, "get_document", AsyncMock(return_value=document))
    monkeypatch.setattr(ingestion.kb_repo, "list_chunks", AsyncMock(return_value=chunks))
    monkeypatch.setattr(
        ingestion, "_embed", AsyncMock(return_value=([[0.0] * 1536], "mistral-embed"))
    )

    result = await ingestion.reindex_document(AsyncMock(), org_id=object(), document_id=object())  # type: ignore[arg-type]

    assert result.embedding_model == "mistral-embed"
    assert document.embedding_model == "mistral-embed"
    assert document.embedding_dimensions == 1536
    assert chunks[0].embedding == [0.0] * 1536


async def test_reindex_all_counts_a_provider_failure_and_continues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.api.v1 import kb
    from app.api.v1.kb import reindex_all_documents

    docs = [(SimpleNamespace(id=i), 1) for i in range(3)]
    monkeypatch.setattr(kb.kb_repo, "list_documents", AsyncMock(return_value=docs))
    monkeypatch.setattr(kb, "subject_org_id", lambda subject: "org")

    async def reindex(db, *, org_id, document_id):  # type: ignore[no-untyped-def]
        if document_id == 1:
            raise ProviderUnavailableError("HTTP 429")
        return SimpleNamespace(chunk_count=2, embedding_model="mistral-embed")

    monkeypatch.setattr(kb.ingestion, "reindex_document", reindex)

    result = await reindex_all_documents(subject=object(), db=object())  # type: ignore[arg-type]

    assert (result.documents, result.chunks, result.failed) == (2, 4, 1)
    assert result.embedding_model == "mistral-embed"
