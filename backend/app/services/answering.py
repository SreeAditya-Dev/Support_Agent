"""RAG answer pipeline with groundedness gate (PLAN.md sections 6.3 and 6.4).

Flow
----
1. Build query from ticket subject + body + last 2 non-internal messages.
2. Retrieve chunks via hybrid search (pgvector + FTS + RRF).
3. If zero chunks -> return escalated suggestion with reason=insufficient_context.
4. Generate answer via GenerationProvider (PLAN 6.3 prompt contract).
5. Citation validation (pure, unit-tested):
   - Every index the model returns must map to a retrieved chunk.
   - A non-null answer with zero valid citations fails the gate.
6. Groundedness gate via DecisionProvider (noul question, P(supported) >= threshold).
   If the gate fails -> escalated, logged.
7. Persist Suggestion row; persist ModelCall rows for generation + groundedness.
8. Return the Suggestion ORM object.

Nothing here commits; callers (FastAPI endpoints) rely on get_db commit-on-return.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import scope_to_org
from app.domain.models import Suggestion, Ticket, TicketMessage
from app.providers.base import DecisionQuestion
from app.providers.factory import decision_provider_for, generation_provider_for
from app.providers.resolver import resolve
from app.repositories import model_calls as mc_repo
from app.repositories import suggestions as suggestions_repo
from app.services.injection import sanitise_injection
from app.services.pii import Record, redact_pii
from app.services.policy import RetrievalScope
from app.services.retrieval import RetrievedChunk, search

logger = logging.getLogger(__name__)

# Max non-internal messages appended to the query.
_MAX_CONTEXT_MESSAGES = 2

# Progress stages the pipeline reports, in order. The SSE endpoint forwards
# these so the UI shows real progress instead of a timed animation.
StageCallback = Callable[[str], Awaitable[None]]
STAGE_RETRIEVING = "retrieving"
STAGE_GENERATING = "generating"
STAGE_VALIDATING = "validating"


# --------------------------------------------------------------------------- #
# Backward-compatible provider shims (delegate to resolver, plan §8.3).
# These exist so existing tests can patch them; production code calls them
# with await, which routes through resolve() -> embedding_provider_for etc.
# --------------------------------------------------------------------------- #
async def get_generation_provider(session: AsyncSession, org_id: UUID):
    resolved = await resolve(session, org_id, "generation")
    return generation_provider_for(resolved)


async def get_decision_provider(session: AsyncSession, org_id: UUID):
    resolved = await resolve(session, org_id, "groundedness")
    return decision_provider_for(resolved)


async def _noop_stage(stage: str) -> None:
    """Default progress sink, so `suggest()` needs no None-checks."""
    return None


# --------------------------------------------------------------------------- #
# pure helpers (fully unit-testable offline)
# --------------------------------------------------------------------------- #

def _build_query(ticket: Ticket, recent_messages: list[TicketMessage]) -> str:
    """Compose the retrieval query string from ticket + last N messages."""
    parts = [ticket.subject, ticket.body]
    # Keep only the last _MAX_CONTEXT_MESSAGES non-internal messages.
    non_internal = [m for m in recent_messages if not m.is_internal]
    for msg in non_internal[-_MAX_CONTEXT_MESSAGES:]:
        parts.append(msg.body)
    return "\n\n".join(p.strip() for p in parts if p and p.strip())


def _strip_injections(text: str, *, source: str, ticket_id: UUID) -> str:
    """Replace prompt-injection spans in untrusted ``text`` with a placeholder."""
    if not get_settings().injection_detection_enabled:
        return text
    clean, findings = sanitise_injection(text)
    if findings:
        logger.warning(
            "answering: removed %d prompt-injection spans from %s for ticket %s",
            len(findings),
            source,
            ticket_id,
        )
    return clean


def _citation_index_re() -> re.Pattern[str]:
    return re.compile(r"\[(\d+)\]")


_MIN_ID_PREFIX = 8

# An inline citation marker: a chunk id (full or shortened) or a [1]-style number.
_CITATION_MARKER = re.compile(
    r"[ \t]*\[(?:[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){0,3}(?:-[0-9a-fA-F]{12})?|\d{1,3})\]"
)


def strip_citation_markers(text: str) -> str:
    """Remove inline source markers so the requester reads a clean reply.

    Agents and owners still see the markers in the draft (and the source chips); this is
    applied only to the text that becomes a public message.
    """
    return _CITATION_MARKER.sub("", text).strip()


def _unique_prefix_match(ref: str, ids: set[str]) -> str | None:
    """The one id that starts with `ref`, when `ref` is long enough to be a real prefix."""
    if len(ref) < _MIN_ID_PREFIX:
        return None
    matches = [chunk_id for chunk_id in ids if chunk_id.startswith(ref.lower())]
    return matches[0] if len(matches) == 1 else None


def validate_citations(
    model_citations: list[str],
    retrieved_chunks: list[RetrievedChunk],
) -> tuple[list[str], bool]:
    """Map model citation refs to real chunk ids and validate them.

    The model may return:
    - Integer strings like "[1]", "1", "2" -> index into retrieved_chunks (1-based).
    - Chunk-id strings (UUID hex) -> looked up directly.

    Returns
    -------
    valid_chunk_ids : list[str]
        The subset of chunk-id strings that actually exist in retrieved_chunks.
    all_valid : bool
        True when every model citation resolved to a real chunk.
        False when any citation was out-of-range or unknown (gate failure).
    """
    id_set = {str(c.chunk_id) for c in retrieved_chunks}
    index_map = {i + 1: str(c.chunk_id) for i, c in enumerate(retrieved_chunks)}

    resolved: list[str] = []
    all_valid = True

    for ref in model_citations:
        ref_str = str(ref).strip().strip("[]")
        # Try as integer index first.
        try:
            idx = int(ref_str)
            chunk_id = index_map.get(idx)
            if chunk_id is None:
                logger.warning(
                    "Citation index %d out of range (got %d chunks)",
                    idx,
                    len(retrieved_chunks),
                )
                all_valid = False
            else:
                if chunk_id not in resolved:
                    resolved.append(chunk_id)
        except ValueError:
            # Try as a direct chunk-id string, or a unique prefix of one (models shorten
            # the 36-character id to its first 8).
            full_id = ref_str if ref_str in id_set else _unique_prefix_match(ref_str, id_set)
            if full_id is not None:
                if full_id not in resolved:
                    resolved.append(full_id)
            else:
                logger.warning("Citation %r does not match any retrieved chunk", ref_str)
                all_valid = False

    return resolved, all_valid


def _extract_citations_from_text(
    answer: str,
    retrieved_chunks: list[RetrievedChunk],
) -> list[int]:
    """Scan answer text for [N] markers and return 1-based indices found."""
    pattern = _citation_index_re()
    return [int(m.group(1)) for m in pattern.finditer(answer)]


# --------------------------------------------------------------------------- #
# main pipeline
# --------------------------------------------------------------------------- #

class AnswerRefusal(Exception):
    """Raised internally when the pipeline escalates without a usable answer."""

    def __init__(self, reason: str, groundedness: float | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.groundedness = groundedness


async def suggest(
    session: AsyncSession,
    *,
    ticket: Ticket,
    recent_messages: list[TicketMessage],
    org_id: UUID,
    on_stage: StageCallback | None = None,
    scope: RetrievalScope | None = None,
    requested_by: UUID | None = None,
) -> Suggestion:
    """Run the full RAG pipeline and persist a Suggestion row.

    Parameters
    ----------
    session:
        Active async session; callers must commit/rollback.
    ticket:
        The ticket ORM object; subject/body are used for retrieval.
    recent_messages:
        Pre-fetched non-internal messages for the ticket (newest-last order
        is fine; we take the tail).
    org_id:
        The owning org, used for retrieval scoping and suggestion persistence.
    on_stage:
        Optional progress sink, awaited at each real pipeline boundary. The SSE
        endpoint uses it to emit events as work actually happens rather than on
        a fixed schedule.
    scope:
        The caller's knowledge boundary. The retrieved chunks are already filtered
        to it, and `validate_citations` only accepts refs that resolve to a
        retrieved chunk — so a citation can never point outside the scope. That is
        the plan §4.4 citation re-check; it needs no second query.
    requested_by:
        The user who asked for the suggestion, stored on the row for the daily
        cap (§7). Optional so batch/offline callers (evals) can omit it.

    Returns
    -------
    Suggestion
        The persisted ORM row (status=pending or status=escalated).
    """
    settings = get_settings()
    report = on_stage or _noop_stage

    # 1. Build query (ticket subject + body + recent messages).
    # Ticket text is attacker-controlled: strip instruction-override spans before it reaches
    # the embedder or the generation model (PLAN.md §12).
    query = _strip_injections(
        _build_query(ticket, recent_messages), source="ticket text", ticket_id=ticket.id
    )

    # Redact PII before every model call (PLAN.md §12). The redacted query is
    # used for retrieval (embedding) *and* generation so PII never reaches a
    # provider, and the redacted context is used for generation.
    query_records: list[Record] = []
    if get_settings().pii_redaction_enabled:
        query, query_records = redact_pii(query)
        if query_records:
            logger.info(
                "answering: redacted %d PII entities in retrieval query for "
                "ticket %s",
                len(query_records),
                ticket.id,
            )

    # 2. Retrieve.
    await report(STAGE_RETRIEVING)
    logger.info("answering: retrieving for ticket %s", ticket.id)
    chunks: list[RetrievedChunk] = await search(
        session,
        org_id=org_id,
        query=query,
        top_k=settings.retrieval_top_k,
        ticket_id=ticket.id,
        scope=scope,
    )

    if not chunks:
        logger.info("answering: no chunks retrieved, escalating ticket %s", ticket.id)
        return await suggestions_repo.create_suggestion(
            session,
            ticket_id=ticket.id,
            org_id=org_id,
            answer=None,
            citations=[],
            confidence=None,
            groundedness=None,
            model=None,
            status="escalated",
            requested_by=requested_by,
        )

    # 3. Generate.
    await report(STAGE_GENERATING)
    logger.info(
        "answering: generating answer for ticket %s (%d chunks)",
        ticket.id,
        len(chunks),
    )
    gen_provider = await get_generation_provider(session, org_id)
    # Knowledge chunks are untrusted too (a poisoned document is an indirect injection), so
    # they get the same treatment as the ticket. The generation model and the groundedness
    # check both see only these cleaned texts.
    chunk_texts: list[str] = []
    chunk_pii_count = 0
    for c in chunks:
        text = _strip_injections(c.content, source=f"KB chunk {c.chunk_id}", ticket_id=ticket.id)
        if get_settings().pii_redaction_enabled:
            text, records = redact_pii(text)
            chunk_pii_count += len(records)
        chunk_texts.append(text)
    context_chunks = [(str(c.chunk_id), text) for c, text in zip(chunks, chunk_texts, strict=True)]
    if chunk_pii_count:
        logger.info(
            "answering: redacted %d PII entities across %d KB chunks for ticket %s",
            chunk_pii_count,
            len(chunks),
            ticket.id,
        )

    gen_result = await gen_provider.answer(
        question=query,
        context_chunks=context_chunks,
    )

    # Record generation call.
    await mc_repo.record(
        session,
        org_id=org_id,
        ticket_id=ticket.id,
        purpose="generation",
        provider=_provider_name(gen_result.model),
        model=gen_result.model,
        input_tokens=gen_result.input_tokens,
        output_tokens=gen_result.output_tokens,
        cost_usd=gen_result.cost_usd,
        latency_ms=gen_result.latency_ms,
    )

    # Insufficient context returned by the model itself.
    if gen_result.answer is None:
        logger.info(
            "answering: model returned null answer for ticket %s, escalating",
            ticket.id,
        )
        return await suggestions_repo.create_suggestion(
            session,
            ticket_id=ticket.id,
            org_id=org_id,
            answer=None,
            citations=[],
            confidence=gen_result.confidence,
            groundedness=None,
            model=gen_result.model,
            status="escalated",
            requested_by=requested_by,
        )

    # 4. Citation validation.
    # Model may return indices from text or from the citations list.
    # Prefer the citations list; fall back to scanning the answer text.
    raw_citations: list[str] = gen_result.citations or []
    if not raw_citations and gen_result.answer:
        # Try to extract [N] markers from the answer text.
        indices = _extract_citations_from_text(gen_result.answer, chunks)
        raw_citations = [str(i) for i in indices]

    valid_chunk_ids, citations_ok = validate_citations(raw_citations, chunks)

    if not valid_chunk_ids:
        # Non-null answer but zero valid citations -> gate failure.
        citations_ok = False

    if not citations_ok:
        logger.warning(
            "answering: citation validation failed for ticket %s (raw=%r)",
            ticket.id,
            raw_citations,
        )

    # 5. Groundedness gate.
    await report(STAGE_VALIDATING)
    logger.info("answering: running groundedness gate for ticket %s", ticket.id)
    context_text = "\n\n".join(f"[{i + 1}] {text}" for i, text in enumerate(chunk_texts))
    groundedness_question = DecisionQuestion(
        key="grounded",
        type="noul",
        instructions=(
            "Is every factual claim in the following answer supported by "
            "the provided context? Return true only if ALL claims have clear "
            "evidence in the context."
        ),
        true_description="All factual claims are directly supported by the context.",
        false_description=(
            "One or more factual claims are not supported by or contradict the context."
        ),
    )
    dec_provider = await get_decision_provider(session, org_id)
    dec_result = await dec_provider.decide(
        text_parts=[
            f"Context:\n{context_text}",
            f"Answer:\n{gen_result.answer}",
        ],
        questions=[groundedness_question],
    )

    # Record groundedness call.
    await mc_repo.record(
        session,
        org_id=org_id,
        ticket_id=ticket.id,
        purpose="groundedness",
        provider=_provider_name(dec_result.model),
        model=dec_result.model,
        input_tokens=dec_result.input_tokens,
        output_tokens=0,
        cost_usd=dec_result.cost_usd,
        latency_ms=dec_result.latency_ms,
    )

    grounded_answer = dec_result.answers.get("grounded")
    p_supported = grounded_answer.probability if grounded_answer is not None else 0.0
    if p_supported is None:
        p_supported = 0.0

    gate_passed = citations_ok and p_supported >= settings.groundedness_threshold

    if not gate_passed:
        logger.warning(
            "answering: groundedness gate FAILED for ticket %s "
            "(p_supported=%.3f, citations_ok=%s, threshold=%.2f); "
            "escalating as eval case",
            ticket.id,
            p_supported,
            citations_ok,
            settings.groundedness_threshold,
        )
        return await suggestions_repo.create_suggestion(
            session,
            ticket_id=ticket.id,
            org_id=org_id,
            answer=gen_result.answer,
            citations=valid_chunk_ids,
            confidence=gen_result.confidence,
            groundedness=p_supported,
            model=gen_result.model,
            status="escalated",
            requested_by=requested_by,
        )

    # 6. Persist passing suggestion.
    logger.info(
        "answering: groundedness gate passed for ticket %s (p_supported=%.3f)",
        ticket.id,
        p_supported,
    )
    return await suggestions_repo.create_suggestion(
        session,
        ticket_id=ticket.id,
        org_id=org_id,
        answer=gen_result.answer,
        citations=valid_chunk_ids,
        confidence=gen_result.confidence,
        groundedness=p_supported,
        model=gen_result.model,
        status="pending",
        requested_by=requested_by,
    )


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def _provider_name(model: str) -> str:
    """Infer a short provider name from a model identifier."""
    model_lower = model.lower()
    if "claude" in model_lower or "anthropic" in model_lower:
        return "anthropic"
    if "gemini" in model_lower:
        return "gemini"
    if "nvidia" in model_lower or "nemotron" in model_lower:
        return "nvidia"
    if "fake" in model_lower:
        return "fake"
    return model_lower.split("-")[0] if "-" in model_lower else model_lower


async def _safe_suggest(
    session: AsyncSession,
    *,
    ticket: Ticket,
    recent_messages: list[TicketMessage],
    org_id: UUID,
    on_stage: StageCallback | None = None,
    scope: RetrievalScope | None = None,
    requested_by: UUID | None = None,
) -> Suggestion:
    """Wrapper that escalates on unexpected exceptions (never 500s the endpoint).

    A failure mid-transaction leaves the session needing a rollback; without one
    the fallback insert below would itself raise ``PendingRollbackError`` and the
    endpoint would 500 exactly where this wrapper exists to prevent it. The
    identifiers are read before the ``try`` because rollback expires ORM
    instances, and touching an expired attribute in async code raises
    ``MissingGreenlet``.
    """
    ticket_id = ticket.id
    try:
        return await suggest(
            session,
            ticket=ticket,
            recent_messages=recent_messages,
            org_id=org_id,
            on_stage=on_stage,
            scope=scope,
            requested_by=requested_by,
        )
    except Exception as exc:
        logger.exception(
            "answering: unhandled exception for ticket %s: %s", ticket_id, exc
        )
        await session.rollback()
        # The rollback dropped the transaction-local role switch and org scope;
        # re-apply them so the fallback insert is still RLS-enforced.
        await scope_to_org(session, org_id)
        return await suggestions_repo.create_suggestion(
            session,
            ticket_id=ticket_id,
            org_id=org_id,
            answer=None,
            citations=[],
            confidence=None,
            groundedness=None,
            model=None,
            status="escalated",
            requested_by=requested_by,
        )
