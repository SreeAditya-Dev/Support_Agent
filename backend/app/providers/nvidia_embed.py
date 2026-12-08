"""NVIDIA NIM adapter for `nvidia/nemotron-3.5-embed-8b` embeddings.

OpenAI-compatible REST surface: `POST {NVIDIA_BASE_URL}/embeddings`.

CRITICAL: `input_type` must be `"passage"` when indexing KB chunks and
`"query"` when searching. Sending the wrong mode degrades retrieval silently —
there is no error, just worse recall.
"""

from __future__ import annotations

import logging

import httpx

from app.core.config import Settings
from app.providers.base import EmbeddingResult

logger = logging.getLogger(__name__)


class NvidiaEmbeddingProvider:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._url = f"{settings.nvidia_base_url.rstrip('/')}/embeddings"

    async def embed(
        self,
        texts: list[str],
        *,
        input_type: str = "passage",
    ) -> EmbeddingResult:
        settings = self._settings
        if not settings.nvidia_api_key:
            raise RuntimeError("NVIDIA_API_KEY is not set")
        if input_type not in ("passage", "query"):
            raise ValueError("input_type must be 'passage' or 'query'")

        body = {
            "model": settings.nvidia_embed_model,
            "input": texts,
            "input_type": input_type,
            "dimensions": settings.embedding_dimensions,
            "encoding_format": "float",
        }
        headers = {
            "Authorization": f"Bearer {settings.nvidia_api_key}",
            "Accept": "application/json",
        }

        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(self._url, json=body, headers=headers)

        if response.status_code >= 400:
            logger.error("NVIDIA NIM error %s: %s", response.status_code, response.text)
            response.raise_for_status()

        data = response.json()
        vectors = [item["embedding"] for item in data.get("data", [])]
        usage = data.get("usage", {})

        return EmbeddingResult(
            vectors=vectors,
            model=settings.nvidia_embed_model,
            input_tokens=int(usage.get("prompt_tokens", 0)),
            cost_usd=0.0,  # dev tier / self-hosted; ledger records tokens anyway
        )
