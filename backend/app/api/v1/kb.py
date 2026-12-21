"""Knowledge-base endpoints — ingestion, listing, reindex, hybrid search.

Week 2 replaced the process-local placeholder store with `kb_documents` +
`kb_chunks` in Postgres. Everything here requires `kb:read` (owner and agent hold
it; a requester does not — enumerating the KB is not a requester surface):

* **Read** scope is `RetrievalScope` (`knowledge_mode`): what the model may quote.
* **Write** scope is `can_write_document` (department *membership*): what a person
  may ingest or delete. They are deliberately different — see plan §4.3. A scoped
  user must name a `department_id`; org-wide (`NULL`) documents are owner-managed.
* `org_id` always comes from the session. A document id from another tenant — or
  from a department the caller cannot write — is a **404**, never a 403.

Ingestion limits (see `app/services/ingestion.py`): 20 MB per upload, 5 MB per
fetched page, 10 s fetch timeout, `http(s)` only, MIME allowlist
(PDF/Markdown/plain text/HTML). Chunking is ~700 tokens with 12% overlap.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status

from app.api.deps import DbSession, RetrievalScopeDep, require_capability, subject_org_id
from app.api.limits import KB_WRITE_GUARDS, MODEL_SPEND_GUARDS
from app.core.config import get_settings
from app.domain.schemas import (
    KbClassification,
    KbDocumentRead,
    KbDocumentStatus,
    KbIngestRequest,
    KbIngestResponse,
    KbReindexAllResponse,
    KbReindexResponse,
    KbSearchHit,
    KbSearchRequest,
    KbSourceCreate,
    KbSourceType,
)
from app.providers.base import ProviderUnavailableError
from app.repositories import kb as kb_repo
from app.services import ingestion, policy
from app.services import retrieval as retrieval_service

router = APIRouter(prefix="/kb", tags=["knowledge-base"])

#: Callers holding `kb:read`; the handler also needs the `Subject` for ABAC.
ReadOnly = Annotated[policy.Subject, Depends(require_capability(policy.KB_READ))]

#: Reindex-all touches every department's documents, so it is owner-only (§8.5).
OrgOnly = Annotated[policy.Subject, Depends(require_capability(policy.ADMIN_ORG))]

#: Returned text per hit on `POST /kb/search`. The endpoint is a retrieval
#: debugging surface; answer generation reads full chunks from the service.
_SEARCH_SNIPPET_CHARS = 800

_STATE_BY_ERROR: tuple[tuple[type[Exception], int], ...] = (
    (ingestion.DocumentNotFoundError, status.HTTP_404_NOT_FOUND),
    (ingestion.SourceTooLargeError, status.HTTP_413_CONTENT_TOO_LARGE),
    (ingestion.UnsupportedSourceError, status.HTTP_415_UNSUPPORTED_MEDIA_TYPE),
    (ingestion.UnsafeUrlError, status.HTTP_400_BAD_REQUEST),
    (ingestion.FetchError, status.HTTP_502_BAD_GATEWAY),
)
_INGESTION_ERROR = status.HTTP_422_UNPROCESSABLE_CONTENT


def _as_http_error(exc: Exception) -> HTTPException:
    """Map an ingestion failure onto an RFC-7807-friendly status code."""
    for error_type, code in _STATE_BY_ERROR:
        if isinstance(exc, error_type):
            return HTTPException(status_code=code, detail=str(exc))
    return HTTPException(status_code=_INGESTION_ERROR, detail=str(exc))


def _require_write(
    subject: policy.Subject, capability: str, department_id: UUID | None
) -> None:
    """403 unless the caller may write a document in `department_id`.

    The message names the actual rule rather than the capability, because the
    common failure is not "you lack kb:ingest" — it is a scoped agent who omitted
    `department_id` and would otherwise create an org-wide document nobody in their
    department can manage.
    """
    if policy.can_write_document(subject, capability, department_id):
        return
    if not policy.allowed(subject, capability):
        detail = f"Requires capability: {capability}"
    elif department_id is None:
        detail = (
            "department_id is required: an org-wide document needs an owner "
            "or org-wide scope"
        )
    else:
        detail = "You are not a member of that department"
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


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
@router.post(
    "/documents",
    response_model=KbIngestResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=KB_WRITE_GUARDS,
)
async def ingest_document(
    payload: KbIngestRequest,
    subject: ReadOnly,
    db: DbSession,
) -> KbIngestResponse:
    """Ingest pasted text/markdown. Idempotent on the content hash."""
    _require_write(subject, policy.KB_INGEST, payload.department_id)
    try:
        result = await ingestion.ingest_text(
            db,
            org_id=subject_org_id(subject),
            title=payload.title,
            content=payload.content,
            source_url=payload.source_url,
            product=payload.product,
            version=payload.version,
            locale=payload.locale,
            department_id=payload.department_id,
            classification=payload.classification.value,
        )
    except ingestion.IngestionError as exc:
        raise _as_http_error(exc) from exc
    return _ingest_response(result)


@router.post(
    "/documents/upload",
    response_model=KbIngestResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=KB_WRITE_GUARDS,
)
async def upload_document(
    subject: ReadOnly,
    db: DbSession,
    file: Annotated[UploadFile, File(description="PDF, Markdown, plain text or HTML")],
    title: Annotated[str | None, Form()] = None,
    product: Annotated[str | None, Form()] = None,
    version: Annotated[str | None, Form()] = None,
    locale: Annotated[str, Form()] = "en",
    department_id: Annotated[UUID | None, Form()] = None,
    classification: Annotated[KbClassification, Form()] = KbClassification.internal,
) -> KbIngestResponse:
    """Multipart upload (`.pdf`, `.md`, `.txt`, `.html`). 20 MB cap."""
    _require_write(subject, policy.KB_INGEST, department_id)
    # Read one byte past the cap so an oversized body is rejected without
    # buffering all of it.
    data = await file.read(ingestion.MAX_UPLOAD_BYTES + 1)
    try:
        result = await ingestion.ingest_file(
            db,
            org_id=subject_org_id(subject),
            filename=file.filename or "upload",
            content_type=file.content_type,
            data=data,
            title=title,
            product=product,
            version=version,
            locale=locale,
            department_id=department_id,
            classification=classification.value,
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
    dependencies=KB_WRITE_GUARDS,
)
async def create_source(
    payload: KbSourceCreate,
    subject: ReadOnly,
    db: DbSession,
) -> KbIngestResponse:
    """Ingest one public documentation page. No crawling, no JS rendering."""
    _require_write(subject, policy.KB_INGEST, payload.department_id)
    try:
        result = await ingestion.ingest_url(
            db,
            org_id=subject_org_id(subject),
            url=payload.url,
            title=payload.title,
            product=payload.product,
            version=payload.version,
            locale=payload.locale,
            department_id=payload.department_id,
            classification=payload.classification.value,
        )
    except ingestion.IngestionError as exc:
        raise _as_http_error(exc) from exc
    return _ingest_response(result)


# --------------------------------------------------------------------------- #
# documents
# --------------------------------------------------------------------------- #
@router.get("/documents", response_model=list[KbDocumentRead])
async def list_documents(
    subject: ReadOnly,
    retrieval_scope: RetrievalScopeDep,
    db: DbSession,
    status_filter: Annotated[KbDocumentStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[KbDocumentRead]:
    rows = await kb_repo.list_documents(
        db,
        org_id=subject_org_id(subject),
        status=status_filter.value if status_filter is not None else None,
        scope=retrieval_scope,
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
            department_id=document.department_id,
            classification=KbClassification(document.classification),
        )
        for document, chunk_count in rows
    ]


async def _writable_document(
    db: DbSession,
    subject: policy.Subject,
    document_id: UUID,
    capability: str,
) -> kb_repo.KbDocument:
    """Fetch a document this caller may mutate, or raise.

    Two separate answers: a document outside the caller's **read** scope is a 404
    (it does not exist for them, same as another tenant's), while one they can read
    but not **write** is a 403 that names the department rule.
    """
    document = await kb_repo.get_document(
        db, org_id=subject_org_id(subject), document_id=document_id
    )
    if document is None or not policy.can_read_document(
        subject,
        department_id=document.department_id,
        classification=document.classification,  # type: ignore[arg-type]
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    _require_write(subject, capability, document.department_id)
    return document


@router.post(
    "/documents/{document_id}/reindex",
    response_model=KbReindexResponse,
    dependencies=KB_WRITE_GUARDS,
)
async def reindex_document(
    document_id: UUID,
    subject: ReadOnly,
    db: DbSession,
) -> KbReindexResponse:
    """Re-embed a document's stored chunks (e.g. after fake → live embeddings)."""
    await _writable_document(db, subject, document_id, policy.KB_INGEST)
    try:
        result = await ingestion.reindex_document(
            db, org_id=subject_org_id(subject), document_id=document_id
        )
    except ingestion.IngestionError as exc:
        raise _as_http_error(exc) from exc
    return KbReindexResponse(
        document_id=result.document.id,
        chunk_count=result.chunk_count,
        embedding_model=result.embedding_model,
        dimensions=get_settings().embedding_dimensions,
    )


@router.post(
    "/documents/reindex-all",
    response_model=KbReindexAllResponse,
    dependencies=KB_WRITE_GUARDS,
)
async def reindex_all_documents(
    subject: OrgOnly,
    db: DbSession,
) -> KbReindexAllResponse:
    """Re-embed every ready document with the active embedding binding (§8.5).

    Reuses the per-document path: stored chunks are re-embedded in place, no
    re-parsing. One failing document does not stop the rest; the response
    carries the failure count so the UI can say so.
    """
    org_id = subject_org_id(subject)
    rows = await kb_repo.list_documents(db, org_id=org_id, status="ready", limit=500)
    documents = 0
    chunks = 0
    failed = 0
    embedding_model: str | None = None
    for document, _chunk_count in rows:
        try:
            result = await ingestion.reindex_document(
                db, org_id=org_id, document_id=document.id
            )
        except (ingestion.IngestionError, ProviderUnavailableError):
            # A rate limit or outage on one document must not abandon the rest.
            failed += 1
            continue
        documents += 1
        chunks += result.chunk_count
        embedding_model = result.embedding_model
    return KbReindexAllResponse(
        documents=documents,
        chunks=chunks,
        embedding_model=embedding_model,
        failed=failed,
    )


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: UUID,
    subject: ReadOnly,
    db: DbSession,
) -> None:
    """Delete a document and its chunks. Write scope, not read scope."""
    await _writable_document(db, subject, document_id, policy.KB_DELETE)
    await kb_repo.delete_document(db, org_id=subject_org_id(subject), document_id=document_id)


# --------------------------------------------------------------------------- #
# search
# --------------------------------------------------------------------------- #
@router.post("/search", response_model=list[KbSearchHit], dependencies=MODEL_SPEND_GUARDS)
async def search(
    payload: KbSearchRequest,
    subject: ReadOnly,
    retrieval_scope: RetrievalScopeDep,
    db: DbSession,
) -> list[KbSearchHit]:
    """Hybrid retrieval (pgvector top 30 + FTS top 30 → RRF k=60 → top N)."""
    results = await retrieval_service.search(
        db,
        org_id=subject_org_id(subject),
        query=payload.query,
        top_k=payload.top_k,
        product=payload.product,
        version=payload.version,
        locale=payload.locale,
        max_per_document=payload.max_per_document,
        scope=retrieval_scope,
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
