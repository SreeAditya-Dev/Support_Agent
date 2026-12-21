"""Mistral AI adapter for `mistral-embed` embeddings.

OpenAI-shaped REST surface: ``POST {MISTRAL_BASE_URL}/embeddings``.

Dimensions
----------
``mistral-embed`` returns **1024**-dimension vectors; the index columns are
``vector(1536)`` (``EMBEDDING_DIMENSIONS``). The adapter right-pads every vector
with zeros to the index width. Appending zeros changes neither a vector's norm
nor any dot product, so cosine similarity (what the HNSW indexes use) is
*exactly* what it would be on the native 1024 dimensions. No migration needed.
A model that returns *more* dimensions than the index holds cannot be padded and
is rejected with :class:`EmbeddingContractError`.

Unlike Nemotron, Mistral does not distinguish passage from query inputs, so
``input_type`` is validated and otherwise ignored.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

import httpx

from app.providers.base import (
    EmbeddingContractError,
    EmbeddingResult,
    ProviderUnavailableError,
)
from app.services.pricing import ModelPrice, estimate_cost

logger = logging.getLogger(__name__)

#: Mistral caps the tokens in one request, so large ingests are sent in slices.
DEFAULT_BATCH_SIZE = 16
_RETRYABLE = frozenset({429, 500, 502, 503, 504})
_MAX_RETRY_WAIT_SECONDS = 8.0


class MistralEmbeddingProvider:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model_id: str,
        dimensions: int = 1536,
        price: ModelPrice | None = None,
        batch_size: int = DEFAULT_BATCH_SIZE,
        max_retries: int = 2,
        timeout: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = f"{base_url.rstrip('/')}/embeddings"
        self._api_key = api_key
        self._model_id = model_id
        self._dimensions = dimensions
        self._price = price
        self._batch_size = max(1, batch_size)
        self._max_retries = max(0, max_retries)
        self._timeout = timeout
        # Injectable so tests can answer without the network.
        self._transport = transport

    async def embed(
        self,
        texts: list[str],
        *,
        input_type: Literal["passage", "query"] = "passage",
    ) -> EmbeddingResult:
        if input_type not in ("passage", "query"):
            raise ValueError("input_type must be 'passage' or 'query'")
        if not self._api_key:
            raise ProviderUnavailableError("Mistral API key is not configured")
        if not texts:
            return EmbeddingResult(vectors=[], model=self._model_id, input_tokens=0, cost_usd=0.0)

        vectors: list[list[float]] = []
        input_tokens = 0
        async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as client:
            for start in range(0, len(texts), self._batch_size):
                batch = texts[start : start + self._batch_size]
                data = await self._post(client, batch)
                vectors.extend(self._vectors_from(data, expected=len(batch)))
                input_tokens += int((data.get("usage") or {}).get("prompt_tokens", 0))

        return EmbeddingResult(
            vectors=vectors,
            model=self._model_id,
            input_tokens=input_tokens,
            cost_usd=estimate_cost(self._model_id, input_tokens, 0, price=self._price),
        )

    async def _post(self, client: httpx.AsyncClient, batch: list[str]) -> dict[str, Any]:
        """POST one slice, retrying rate limits and transient 5xx a couple of times."""
        body = {"model": self._model_id, "input": batch}
        headers = {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}
        for attempt in range(self._max_retries + 1):
            try:
                response = await client.post(self._url, json=body, headers=headers)
            except httpx.HTTPError as exc:
                if attempt < self._max_retries:
                    await asyncio.sleep(self._backoff(attempt, None))
                    continue
                raise ProviderUnavailableError(
                    f"Mistral embeddings request failed: {type(exc).__name__}"
                ) from exc

            if response.status_code < 400:
                return dict(response.json())
            if response.status_code in _RETRYABLE and attempt < self._max_retries:
                await asyncio.sleep(self._backoff(attempt, response.headers.get("retry-after")))
                continue
            raise ProviderUnavailableError(
                f"Mistral embeddings returned HTTP {response.status_code}: "
                f"{_error_message(response)}"
            )
        raise ProviderUnavailableError("Mistral embeddings request failed")  # pragma: no cover

    @staticmethod
    def _backoff(attempt: int, retry_after: str | None) -> float:
        try:
            if retry_after is not None:
                return min(float(retry_after), _MAX_RETRY_WAIT_SECONDS)
        except ValueError:
            pass
        return min(1.0 * (2**attempt), _MAX_RETRY_WAIT_SECONDS)

    def _vectors_from(self, data: dict[str, Any], *, expected: int) -> list[list[float]]:
        items = sorted(data.get("data") or [], key=lambda item: item.get("index", 0))
        if len(items) != expected:
            raise EmbeddingContractError(
                f"Mistral returned {len(items)} embeddings for {expected} inputs"
            )
        padded: list[list[float]] = []
        for item in items:
            vector = [float(value) for value in item["embedding"]]
            if len(vector) > self._dimensions:
                raise EmbeddingContractError(
                    f"{self._model_id} returned {len(vector)} dimensions; "
                    f"the index holds {self._dimensions} and cannot truncate"
                )
            padded.append(vector + [0.0] * (self._dimensions - len(vector)))
        return padded


def _error_message(response: httpx.Response) -> str:
    """The provider's own message, trimmed; never echoes request headers or the key."""
    try:
        payload = response.json()
    except ValueError:
        return response.text[:200]
    message = payload.get("message") or payload.get("detail") or payload.get("error")
    return str(message)[:200] if message else response.text[:200]
