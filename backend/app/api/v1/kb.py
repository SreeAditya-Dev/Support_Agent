"""Knowledge-base endpoints — ingestion is stubbed until the worker lands.

The placeholder store is keyed by `org_id` so one tenant can never retrieve
another tenant's chunks. It is still process-local (restart loses it); Week 2
moves ingestion/retrieval onto `kb_documents` + `kb_chunks`.
"""

from __future__ import annotations

import re
from uuid import UUID, uuid4

from fastapi import APIRouter

from app.api.deps import CurrentUser
from app.core.config import get_settings
from app.domain.schemas import (
    KbIngestRequest,
    KbIngestResponse,
    KbSearchHit,
    KbSearchRequest,
)
from app.providers.registry import get_embedding_provider

router = APIRouter(prefix="/kb", tags=["knowledge-base"])

# Placeholder store: org_id -> [(chunk_id, text, vector)]
_CHUNKS: dict[UUID, list[tuple[str, str, list[float]]]] = {}


def chunk_text(text: str, max_tokens: int = 700) -> list[str]:
    """Heading-aware chunker placeholder. ~4 chars/token, 12% overlap."""
    max_chars = max_tokens * 4
    overlap = int(max_chars * 0.12)
    sections = re.split(r"\n(?=#{1,6}\s)", text)
    chunks: list[str] = []
    for section in sections:
        section = section.strip()
        if not section:
            continue
        if len(section) <= max_chars:
            chunks.append(section)
            continue
        start = 0
        while start < len(section):
            end = start + max_chars
            chunks.append(section[start:end])
            if end >= len(section):
                break
            start = end - overlap
    return chunks


@router.post("/documents", response_model=KbIngestResponse)
async def ingest_document(payload: KbIngestRequest, user: CurrentUser) -> KbIngestResponse:
    settings = get_settings()
    provider = get_embedding_provider()

    chunks = chunk_text(payload.content)
    # `passage` for indexing — never `query` here.
    result = await provider.embed(chunks, input_type="passage")

    document_id = uuid4()
    org_chunks = _CHUNKS.setdefault(user.org_id, [])
    for index, (text, vector) in enumerate(zip(chunks, result.vectors, strict=True)):
        org_chunks.append((f"{document_id}#{index}", text, vector))

    return KbIngestResponse(
        document_id=document_id,
        chunk_count=len(chunks),
        embedding_model=result.model,
        dimensions=settings.embedding_dimensions,
    )


@router.post("/search", response_model=list[KbSearchHit])
async def search(payload: KbSearchRequest, user: CurrentUser) -> list[KbSearchHit]:
    org_chunks = _CHUNKS.get(user.org_id, [])
    if not org_chunks:
        return []

    provider = get_embedding_provider()
    # `query` for search — never `passage` here.
    result = await provider.embed([payload.query], input_type="query")
    query_vector = result.vectors[0]

    scored = []
    for chunk_id, text, vector in org_chunks:
        score = sum(a * b for a, b in zip(query_vector, vector, strict=True))
        scored.append(KbSearchHit(chunk_id=chunk_id, score=round(score, 4), text=text[:300]))

    scored.sort(key=lambda hit: hit.score, reverse=True)
    return scored[: payload.top_k]
