"""Knowledge-base queries — always org-scoped.

Retrieval itself (vector + full-text candidate lists, RRF) lives in
`app/services/retrieval.py`; this module owns the row-level reads/writes and the
two candidate queries, so `org_id` filtering cannot be forgotten at the call
site.

Every statement filters `kb_chunks.org_id` **and** joins `kb_documents` on the
same org with `status = 'ready'`. A chunk row can only be returned when its
parent document is ready and belongs to the caller's tenant.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import ColumnElement, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import KbChunk, KbDocument


def utcnow() -> datetime:
    return datetime.now(UTC)


# --------------------------------------------------------------------------- #
# documents
# --------------------------------------------------------------------------- #
async def create_document(
    session: AsyncSession,
    *,
    org_id: UUID,
    title: str,
    source_type: str = "text",
    source_url: str | None = None,
    product: str | None = None,
    version: str | None = None,
    locale: str = "en",
    status: str = "ready",
    content_hash: str | None = None,
) -> KbDocument:
    document = KbDocument(
        org_id=org_id,
        title=title,
        source_type=source_type,
        source_url=source_url,
        product=product,
        version=version,
        locale=locale,
        status=status,
        content_hash=content_hash,
    )
    session.add(document)
    await session.flush()
    return document


async def get_document(
    session: AsyncSession, *, org_id: UUID, document_id: UUID
) -> KbDocument | None:
    return await session.scalar(
        select(KbDocument).where(
            KbDocument.org_id == org_id, KbDocument.id == document_id
        )
    )


async def find_by_content_hash(
    session: AsyncSession, *, org_id: UUID, content_hash: str
) -> KbDocument | None:
    return await session.scalar(
        select(KbDocument)
        .where(KbDocument.org_id == org_id, KbDocument.content_hash == content_hash)
        .order_by(KbDocument.updated_at.desc())
        .limit(1)
    )


async def list_documents(
    session: AsyncSession,
    *,
    org_id: UUID,
    status: str | None = None,
    limit: int = 100,
) -> list[tuple[KbDocument, int]]:
    """Returns `(document, chunk_count)` — one round trip via a grouped subquery."""
    counts = (
        select(KbChunk.document_id, func.count().label("chunk_count"))
        .where(KbChunk.org_id == org_id)
        .group_by(KbChunk.document_id)
        .subquery()
    )
    statement = (
        select(KbDocument, func.coalesce(counts.c.chunk_count, 0))
        .outerjoin(counts, counts.c.document_id == KbDocument.id)
        .where(KbDocument.org_id == org_id)
        .order_by(KbDocument.updated_at.desc())
        .limit(limit)
    )
    if status is not None:
        statement = statement.where(KbDocument.status == status)

    rows = (await session.execute(statement)).all()
    return [(row[0], int(row[1])) for row in rows]


async def delete_document(
    session: AsyncSession, *, org_id: UUID, document_id: UUID
) -> bool:
    """Delete a document (chunks cascade). Returns False for a foreign id."""
    result = await session.execute(
        delete(KbDocument).where(
            KbDocument.org_id == org_id, KbDocument.id == document_id
        )
    )
    return bool(cast(Any, result).rowcount)


# --------------------------------------------------------------------------- #
# chunks
# --------------------------------------------------------------------------- #
async def create_chunks(
    session: AsyncSession,
    *,
    org_id: UUID,
    document_id: UUID,
    rows: Iterable[tuple[int, str, str | None, int, list[float] | None]],
) -> int:
    """Bulk-insert `(chunk_index, content, section_path, token_count, embedding)`."""
    materialized = list(rows)
    session.add_all(
        [
            KbChunk(
                org_id=org_id,
                document_id=document_id,
                chunk_index=index,
                content=content,
                section_path=section_path,
                token_count=token_count,
                embedding=embedding,
            )
            for index, content, section_path, token_count, embedding in materialized
        ]
    )
    await session.flush()
    return len(materialized)


async def count_chunks(
    session: AsyncSession, *, org_id: UUID, document_id: UUID
) -> int:
    return int(
        await session.scalar(
            select(func.count())
            .select_from(KbChunk)
            .where(KbChunk.org_id == org_id, KbChunk.document_id == document_id)
        )
        or 0
    )


async def list_chunks(
    session: AsyncSession, *, org_id: UUID, document_id: UUID
) -> list[KbChunk]:
    statement = (
        select(KbChunk)
        .where(KbChunk.org_id == org_id, KbChunk.document_id == document_id)
        .order_by(KbChunk.chunk_index)
    )
    return list(await session.scalars(statement))


async def delete_chunks(
    session: AsyncSession, *, org_id: UUID, document_id: UUID
) -> int:
    result = await session.execute(
        delete(KbChunk).where(
            KbChunk.org_id == org_id, KbChunk.document_id == document_id
        )
    )
    return int(cast(Any, result).rowcount or 0)


# --------------------------------------------------------------------------- #
# retrieval candidates
# --------------------------------------------------------------------------- #
def _document_filters(
    *,
    org_id: UUID,
    product: str | None,
    version: str | None,
    locale: str | None,
) -> list[ColumnElement[bool]]:
    """Filters applied *before* ranking — never after, so nothing leaks."""
    filters: list[ColumnElement[bool]] = [
        KbChunk.org_id == org_id,
        KbDocument.org_id == org_id,
        KbDocument.status == "ready",
    ]
    if product is not None:
        filters.append(KbDocument.product == product)
    if version is not None:
        filters.append(KbDocument.version == version)
    if locale is not None:
        filters.append(KbDocument.locale == locale)
    return filters


async def vector_candidates(
    session: AsyncSession,
    *,
    org_id: UUID,
    embedding: list[float],
    limit: int = 30,
    product: str | None = None,
    version: str | None = None,
    locale: str | None = None,
) -> list[tuple[UUID, float]]:
    """Top-`limit` chunks by cosine similarity: `(chunk_id, similarity)`.

    pgvector's `<=>` is cosine *distance*, so `1 - distance` is the similarity
    used for reporting. The score never drives filtering — RRF ranks by position.
    """
    distance = KbChunk.embedding.cosine_distance(embedding)
    statement = (
        select(KbChunk.id, (1 - distance).label("score"))
        .join(KbDocument, KbDocument.id == KbChunk.document_id)
        .where(KbChunk.embedding.is_not(None), *_document_filters(
            org_id=org_id, product=product, version=version, locale=locale
        ))
        .order_by(distance)
        .limit(limit)
    )
    return [(row[0], float(row[1])) for row in (await session.execute(statement)).all()]


async def text_candidates(
    session: AsyncSession,
    *,
    org_id: UUID,
    tsquery: str,
    limit: int = 30,
    product: str | None = None,
    version: str | None = None,
    locale: str | None = None,
) -> list[tuple[UUID, float]]:
    """Top-`limit` chunks by full-text rank using the generated `tsv` column.

    `tsquery` is a pre-built, sanitized `to_tsquery` string (`a | b | c`) — see
    `retrieval.build_tsquery`. OR-ing the terms is deliberate: an AND query
    returns nothing for the long, conversational queries that support tickets
    produce.
    """
    query = func.to_tsquery("simple", tsquery)
    rank = func.ts_rank_cd(KbChunk.tsv, query)
    statement = (
        select(KbChunk.id, rank.label("score"))
        .join(KbDocument, KbDocument.id == KbChunk.document_id)
        .where(KbChunk.tsv.op("@@")(query), *_document_filters(
            org_id=org_id, product=product, version=version, locale=locale
        ))
        .order_by(rank.desc())
        .limit(limit)
    )
    return [(row[0], float(row[1])) for row in (await session.execute(statement)).all()]


async def chunks_by_ids(
    session: AsyncSession, *, org_id: UUID, chunk_ids: Sequence[UUID]
) -> dict[UUID, tuple[KbChunk, KbDocument]]:
    """Hydrate chunk + parent document for the fused result ids (org-scoped)."""
    if not chunk_ids:
        return {}

    statement = (
        select(KbChunk, KbDocument)
        .join(KbDocument, KbDocument.id == KbChunk.document_id)
        .where(
            KbChunk.org_id == org_id,
            KbDocument.org_id == org_id,
            KbDocument.status == "ready",
            KbChunk.id.in_(list(chunk_ids)),
        )
    )
    return {
        chunk.id: (chunk, document)
        for chunk, document in (await session.execute(statement)).all()
    }
