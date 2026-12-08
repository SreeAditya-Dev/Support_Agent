"""Knowledge-base endpoints — ingestion, listing, reindex, hybrid search.

Week 2 replaced the process-local placeholder store with `kb_documents` +
`kb_chunks` in Postgres. Everything here is **internal-role only** (owner/agent):

* KB management is an admin surface in PLAN §8; a requester has no reason to
  enumerate or search the knowledge base directly, and they cannot ingest.
* `org_id` always comes from the session. A document id from another tenant is a
  **404**, never a 403 (a 403 would confirm the UUID exists).

Ingestion limits (see `app/services/ingestion.py`): 20 MB per upload, 5 MB per
fetched page, 10 s fetch timeout, `http(s)` only, MIME allowlist
(PDF/Markdown/plain text/HTML). Chunking is ~700 tokens with 12% overlap.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status

from app.api.deps import DbSession, require_role
from app.core.config import get_settings
from app.domain.models import User
from app.domain.schemas import (
    KbDocumentRead,
    KbDocumentStatus,
    KbIngestRequest,
    KbIngestResponse,
    KbReindexResponse,
    KbSearchHit,
    KbSearchRequest,
    KbSourceCreate,
    KbSourceType,
)
from app.repositories import kb as kb_repo
from app.services import ingestion
from app.services import retrieval as retrieval_service
from app.services.permissions import AGENT, OWNER

router = APIRouter(prefix="/kb", tags=["knowledge-base"])

InternalUser = Annotated[User, Depends(require_role(OWNER, AGENT))]

#: Returned text per hit on `POST /kb/search`. The endpoint is a retrieval
#: debugging surface; answer generation reads full chunks from the service.
_SEARCH_SNIPPET_CHARS = 800

_STATUS_BY_ERROR: tuple[tuple[type[Exception], int], ...] = (
    (ingestion.DocumentNotFoundError, status.HTTP_404_NOT_FOUND),
    (ingestion.SourceTooLargeError, status.HTTP_413_CONTENT_TOO_LARGE),
    (ingestion.UnsupportedSourceError, status.HTTP_415_UNSUPPORTED_MEDIA_TYPE),
    (ingestion.UnsafeUrlError, status.HTTP_400_BAD_REQUEST),
    (ingestion.FetchError, status.HTTP_502_BAD_GATEWAY),
)
_INGESTION_ERROR = status.HTTP_422_UNPROCESSABLE_CONTENT


def _as_http_error(exc: Exception) -> HTTPException:
    """Map an ingestion failure onto an RFC-7807-friendly status code."""
    for error_type, code in _STATUS_BY_ERROR:
        if isinstance(exc, error_type):
            return HTTPException(status_code=code, detail=str(exc))
    return HTTPException(status_code=_INGESTION_ERROR, detail=str(exc))


def _ingest_response(result: ingestion.IngestedDocument) -> KbIngestResponse:
    document = result.document
    return KbIngestResponse(
        document_id=document.id,
        chunk_count=result.chunk_count,
        embedding_model=result.embedding_model,
        dimensions=get_settings().embedding_dimensions,
        status=KbDocumentStatus(document.status),
        source_type=KbSourceType(document.source_type),
        reused=result.reused,
    )


# --------------------------------------------------------------------------- #
# ingestion
# --------------------------------------------------------------------------- #
@router.post("/documents", response_model=KbIngestResponse)
async def ingest_document(
    payload: KbIngestRequest,
    user: InternalUser,
    db: DbSession,
) -> KbIngestResponse:
    """Ingest pasted text/markdown. Idempotent on the content hash."""
    try:
        result = await ingestion.ingest_text(
            db,
            org_id=user.org_id,
            title=payload.title,
            content=payload.content,
            source_url=payload.source_url,
            product=payload.product,
            version=payload.version,
            locale=payload.locale,
        )
    except ingestion.IngestionError as exc:
        raise _as_http_error(exc) from exc
    return _ingest_response(result)


@router.post(
    "/documents/upload",
    response_model=KbIngestResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    user: InternalUser,
    db: DbSession,
    file: Annotated[UploadFile, File(description="PDF, Markdown, plain text or HTML")],
    title: Annotated[str | None, Form()] = None,
    product: Annotated[str | None, Form()] = None,
    version: Annotated[str | None, Form()] = None,
    locale: Annotated[str, Form()] = "en",
) -> KbIngestResponse:
    """Multipart upload (`.pdf`, `.md`, `.txt`, `.html`). 20 MB cap."""
    # Read one byte past the cap so an oversized body is rejected without
    # buffering all of it.
    data = await file.read(ingestion.MAX_UPLOAD_BYTES + 1)
    try:
        result = await ingestion.ingest_file(
            db,
            org_id=user.org_id,
            filename=file.filename or "upload",
            content_type=file.content_type,
            data=data,
            title=title,
            product=product,
            version=version,
            locale=locale,
        )
    except ingestion.IngestionError as exc:
        raise _as_http_error(exc) from exc
    finally:
        await file.close()
    return _ingest_response(result)


@router.post(
    "/sources",
    response_model=KbIngestResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_source(
    payload: KbSourceCreate,
    user: InternalUser,
    db: DbSession,
) -> KbIngestResponse:
    """Ingest one public documentation page. No crawling, no JS rendering."""
    try:
        result = await ingestion.ingest_url(
            db,
            org_id=user.org_id,
            url=payload.url,
            title=payload.title,
            product=payload.product,
            version=payload.version,
            locale=payload.locale,
        )
    except ingestion.IngestionError as exc:
        raise _as_http_error(exc) from exc
    return _ingest_response(result)


# --------------------------------------------------------------------------- #
# documents
# --------------------------------------------------------------------------- #
@router.get("/documents", response_model=list[KbDocumentRead])
async def list_documents(
    user: InternalUser,
    db: DbSession,
    status_filter: Annotated[KbDocumentStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[KbDocumentRead]:
    rows = await kb_repo.list_documents(
        db,
        org_id=user.org_id,
        status=status_filter.value if status_filter is not None else None,
        limit=limit,
    )
    return [
        KbDocumentRead(
            id=document.id,
            title=document.title,
            source_type=document.source_type,
            source_url=document.source_url,
            product=document.product,
            version=document.version,
            locale=document.locale,
            status=KbDocumentStatus(document.status),
            content_hash=document.content_hash,
            updated_at=document.updated_at,
            chunk_count=chunk_count,
        )
        for document, chunk_count in rows
    ]


@router.post("/documents/{document_id}/reindex", response_model=KbReindexResponse)
async def reindex_document(
    document_id: UUID,
    user: InternalUser,
    db: DbSession,
) -> KbReindexResponse:
    """Re-embed a document's stored chunks (e.g. after fake → live embeddings)."""
    try:
        result = await ingestion.reindex_document(
            db, org_id=user.org_id, document_id=document_id
        )
    except ingestion.IngestionError as exc:
        raise _as_http_error(exc) from exc
    return KbReindexResponse(
        document_id=result.document.id,
        chunk_count=result.chunk_count,
        embedding_model=result.embedding_model,
        dimensions=get_settings().embedding_dimensions,
    )


# --------------------------------------------------------------------------- #
# search
# --------------------------------------------------------------------------- #
@router.post("/search", response_model=list[KbSearchHit])
async def search(payload: KbSearchRequest, user: InternalUser, db: DbSession) -> list[KbSearchHit]:
    """Hybrid retrieval (pgvector top 30 + FTS top 30 → RRF k=60 → top N)."""
    results = await retrieval_service.search(
        db,
        org_id=user.org_id,
        query=payload.query,
        top_k=payload.top_k,
        product=payload.product,
        version=payload.version,
        locale=payload.locale,
        max_per_document=payload.max_per_document,
    )
    return [
        KbSearchHit(
            chunk_id=str(hit.chunk_id),
            score=round(hit.score, 6),
            text=hit.content[:_SEARCH_SNIPPET_CHARS],
            document_id=str(hit.document_id),
            document_title=hit.document_title,
            section_path=hit.section_path,
            chunk_index=hit.chunk_index,
            vector_score=hit.vector_score,
            text_score=hit.text_score,
        )
        for hit in results
    ]
