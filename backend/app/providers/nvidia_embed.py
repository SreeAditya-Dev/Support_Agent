"""NVIDIA NIM adapter for `nvidia/nemotron-3.5-embed-8b` embeddings.

OpenAI-compatible REST surface: `POST {NVIDIA_BASE_URL}/embeddings`.

CRITICAL: `input_type` must be `"passage"` when indexing KB chunks and
`"query"` when searching. Sending the wrong mode degrades retrieval silently —
there is no error, just worse recall.
"""

from __future__ import annotations

import logging

import httpx

from app.providers.base import EmbeddingResult, ProviderUnavailableError
from app.services.pricing import ModelPrice, estimate_cost

logger = logging.getLogger(__name__)


class NvidiaEmbeddingProvider:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model_id: str,
        dimensions: int = 1536,
        price: ModelPrice | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model_id = model_id
        self._dimensions = dimensions
        self._price = price
        self._url = f"{self._base_url}/embeddings"

    async def embed(
        self,
        texts: list[str],
        *,
        input_type: str = "passage",
    ) -> EmbeddingResult:
        if not self._api_key:
            raise RuntimeError("NVIDIA_API_KEY is not set")
        if input_type not in ("passage", "query"):
            raise ValueError("input_type must be 'passage' or 'query'")

        body = {
            "model": self._model_id,
            "input": texts,
            "input_type": input_type,
            "dimensions": self._dimensions,
            "encoding_format": "float",
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
        }

        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(self._url, json=body, headers=headers)

        if response.status_code >= 400:
            logger.error("NVIDIA NIM error %s: %s", response.status_code, response.text)
            raise ProviderUnavailableError(f"NVIDIA NIM returned HTTP {response.status_code}")

        data = response.json()
        vectors = [item["embedding"] for item in data.get("data", [])]
        usage = data.get("usage", {})
        input_tokens = int(usage.get("prompt_tokens", 0))

        return EmbeddingResult(
            vectors=vectors,
            model=self._model_id,
            input_tokens=input_tokens,
            cost_usd=estimate_cost(
                self._model_id, input_tokens, 0, price=self._price
            ),
        )
