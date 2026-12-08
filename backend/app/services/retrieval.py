"""Hybrid retrieval: pgvector cosine + Postgres full-text, fused with RRF.

Design (PLAN §6.2), scoped down to what Week 2 accepts:

1. **Candidates** — vector top 30 (HNSW, `vector_cosine_ops`) and full-text top
   30 (GIN on the generated `tsv`), both filtered by `org_id`, `status='ready'`,
   product/version/locale **inside** the SQL. Filters are never applied after
   ranking, so a foreign or non-ready document cannot be surfaced.
2. **Fusion** — Reciprocal Rank Fusion with `k=60`:
   `score(d) = Σ 1 / (k + rank_i(d))` over the lists that contain `d`. RRF needs
   no score normalization, which is exactly why it survives mixing a cosine
   similarity with a `ts_rank_cd` value that live on different scales.
3. **Diversity** — a per-document cap (default 3) so one long article cannot
   fill the result set (PLAN §6.2 "Diversity").

Deferred: the multilingual cross-encoder reranker (`bge-reranker-v2-m3`) over
the top 20 → top 6, and the LLM query rewrite. Both are P1 in PLAN §6.2 and RRF
is sufficient for the Week-2 acceptance test ("search returns relevant chunks
with filters"). When the reranker lands it takes `fused` and re-orders it; it
does not change the candidate queries or the filters.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.providers.registry import get_embedding_provider
from app.repositories import kb as kb_repo

# Candidate pool per retriever, before fusion (PLAN §6.2: vector top 30 + FTS top 30).
CANDIDATE_LIMIT = 30
RRF_K = 60
DEFAULT_MAX_PER_DOCUMENT = 3
MAX_QUERY_TERMS = 32
_MIN_TERM_LENGTH = 2

_TERM_RE = re.compile(r"[0-9a-z]+")


@dataclass(slots=True)
class RetrievedChunk:
    chunk_id: UUID
    document_id: UUID
    document_title: str
    content: str
    section_path: str | None
    chunk_index: int
    score: float
    vector_score: float | None = None
    text_score: float | None = None


# --------------------------------------------------------------------------- #
# pure helpers (unit-tested offline)
# --------------------------------------------------------------------------- #
def build_tsquery(query: str) -> str | None:
    """Turn free text into a safe `to_tsquery` string, or None if it has no terms.

    Terms are lowercased alphanumerics OR-ed together. Sanitizing in Python (not
    by escaping) means `to_tsquery` can never see `&`, `|`, `!`, `(`, `:` or `*`
    typed by a user, so a malformed query degrades to "no full-text candidates"
    instead of a 500.
    """
    seen: dict[str, None] = {}
    for term in _TERM_RE.findall(query.lower()):
        if len(term) < _MIN_TERM_LENGTH and not term.isdigit():
            continue
        seen.setdefault(term, None)
        if len(seen) >= MAX_QUERY_TERMS:
            break
    if not seen:
        return None
    return " | ".join(seen)


def rrf_fuse(
    rankings: list[list[UUID]], *, k: int = RRF_K, limit: int | None = None
) -> list[tuple[UUID, float]]:
    """Reciprocal Rank Fusion of ranked id lists (rank starts at 1).

    A document appearing in both lists gets both contributions, so agreement
    between the two retrievers always outranks a single strong hit.
    """
    scores: dict[UUID, float] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)

    fused = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    return fused[:limit] if limit is not None else fused


def apply_document_cap(
    ranked: list[tuple[UUID, float]],
    document_ids: dict[UUID, UUID],
    *,
    max_per_document: int = DEFAULT_MAX_PER_DOCUMENT,
) -> list[tuple[UUID, float]]:
    """Keep at most `max_per_document` chunks per document, preserving order."""
    counts: dict[UUID, int] = {}
    kept: list[tuple[UUID, float]] = []
    for chunk_id, score in ranked:
        document_id = document_ids[chunk_id]
        if counts.get(document_id, 0) >= max_per_document:
            continue
        counts[document_id] = counts.get(document_id, 0) + 1
        kept.append((chunk_id, score))
    return kept


# --------------------------------------------------------------------------- #
# search
# --------------------------------------------------------------------------- #
async def search(
    session: AsyncSession,
    *,
    org_id: UUID,
    query: str,
    top_k: int = 8,
    product: str | None = None,
    version: str | None = None,
    locale: str | None = None,
    max_per_document: int = DEFAULT_MAX_PER_DOCUMENT,
) -> list[RetrievedChunk]:
    """Hybrid search for one tenant. Returns at most `top_k` chunks."""
    text = query.strip()
    if not text:
        return []

    provider = get_embedding_provider()
    # `query` for search — never `passage` here.
    embedding = (await provider.embed([text], input_type="query")).vectors[0]

    vector_hits = await kb_repo.vector_candidates(
        session,
        org_id=org_id,
        embedding=embedding,
        limit=CANDIDATE_LIMIT,
        product=product,
        version=version,
        locale=locale,
    )

    text_hits: list[tuple[UUID, float]] = []
    tsquery = build_tsquery(text)
    if tsquery is not None:
        text_hits = await kb_repo.text_candidates(
            session,
            org_id=org_id,
            tsquery=tsquery,
            limit=CANDIDATE_LIMIT,
            product=product,
            version=version,
            locale=locale,
        )

    vector_scores = dict(vector_hits)
    text_scores = dict(text_hits)

    fused = rrf_fuse(
        [[chunk_id for chunk_id, _ in vector_hits], [chunk_id for chunk_id, _ in text_hits]]
    )
    if not fused:
        return []

    # Cap per document *before* hydrating so we never fetch rows we drop.
    # Hydration is one query and is org-scoped again (defence in depth).
    fused_ids = [chunk_id for chunk_id, _ in fused]
    hydrated = await kb_repo.chunks_by_ids(session, org_id=org_id, chunk_ids=fused_ids)
    document_ids = {chunk_id: chunk.document_id for chunk_id, (chunk, _) in hydrated.items()}

    fused = apply_document_cap(
        [(chunk_id, score) for chunk_id, score in fused if chunk_id in hydrated],
        document_ids,
        max_per_document=max_per_document,
    )

    results: list[RetrievedChunk] = []
    for chunk_id, score in fused[: max(1, top_k)]:
        chunk, document = hydrated[chunk_id]
        results.append(
            RetrievedChunk(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                document_title=document.title,
                content=chunk.content,
                section_path=chunk.section_path,
                chunk_index=chunk.chunk_index,
                score=round(score, 6),
                vector_score=round(vector_scores[chunk_id], 6)
                if chunk_id in vector_scores
                else None,
                text_score=round(text_scores[chunk_id], 6) if chunk_id in text_scores else None,
            )
        )
    return results
