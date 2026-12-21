"""Duplicate / related ticket detection (PLAN.md section 6.5).

Flow
----
1. Embed the ticket text with input_type="passage" (indexing mode).
   Persist the vector back to tickets.embedding if it was null or stale.
2. Cosine-search tickets in the same org for near-neighbours using the
   stored embedding as the query vector (input_type="query").
3. Filter candidates below the duplicate_cosine_threshold, over-fetch
   by 3x and re-rank by similarity, then cap at ``limit``.
4. ONE Decision call covers all candidates simultaneously (noul question
   per candidate pair, keyed dup_0..dup_n).
5. Build RelatedTicket objects; unverified candidates are still returned
   with verified=False so the UI can show "similar" vs "duplicate".

Important notes:
- Never auto-close, auto-merge, or write ticket.duplicate_of.
- prior_resolution is the accepted suggestion answer (preferred) or the
  last public agent message -- only for resolved tickets.
- Nemotron requires input_type="passage" for indexing and "query" for
  searching.  Wrong mode degrades recall silently.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.domain.models import Suggestion, Ticket, TicketMessage
from app.domain.schemas import RelatedTicket
from app.providers.base import DecisionAnswer, DecisionQuestion
from app.providers.factory import decision_provider_for, embedding_provider_for
from app.providers.resolver import resolve
from app.repositories import model_calls as mc_repo
from app.services.pii import redact_pii
from app.services.policy import TicketScope

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Backward-compatible provider shims (delegate to resolver, plan §8.3).
# --------------------------------------------------------------------------- #
async def get_embedding_provider(session: AsyncSession, org_id: UUID):
    resolved = await resolve(session, org_id, "embedding")
    return embedding_provider_for(resolved)


async def _current_embedding_model(session: AsyncSession, org_id: UUID) -> str:
    """Id of the model that embeds for this org right now (binding, env or fake)."""
    return (await resolve(session, org_id, "embedding")).model_id


async def get_decision_provider(session: AsyncSession, org_id: UUID):
    resolved = await resolve(session, org_id, "decision")
    return decision_provider_for(resolved)


_PROVIDER_NAMES: dict[str, str] = {
    "nvidia": "nvidia",
    "nemotron": "nvidia",
    "claude": "anthropic",
    "anthropic": "anthropic",
    "gemini": "gemini",
    "fake": "fake",
}


def _provider_name(model: str) -> str:
    for key, name in _PROVIDER_NAMES.items():
        if key in model.lower():
            return name
    return model.lower().split("-")[0] if "-" in model else model.lower()


# --------------------------------------------------------------------------- #
# embedding helpers
# --------------------------------------------------------------------------- #

async def _ensure_ticket_embedding(
    session: AsyncSession,
    ticket: Ticket,
    *,
    org_id: UUID,
    ticket_id: UUID,
    model: str,
) -> list[float]:
    """Return the ticket embedding, computing and persisting it when missing or stale.

    A stored vector is only reusable when it was made by ``model``: vectors from
    different models live in different spaces and their cosine similarity means nothing.
    A missing ``embedding_model`` (rows from before it was recorded) counts as stale.

    Uses input_type="passage" (indexing mode).
    Records the embedding call in model_calls for cost tracking.
    """
    if ticket.embedding is not None and ticket.embedding_model == model:
        return list(ticket.embedding)

    text_to_embed = f"{ticket.subject}\n\n{ticket.body}"

    # Redact PII before every model call (PLAN.md §12).
    if get_settings().pii_redaction_enabled:
        redacted_text, embed_records = redact_pii(text_to_embed)
        if embed_records:
            logger.info(
                "dedupe: redacted %d PII entities before embedding ticket %s",
                len(embed_records),
                ticket_id,
            )
        text_to_embed = redacted_text

    provider = await get_embedding_provider(session, org_id)
    t0 = time.perf_counter()
    result = await provider.embed([text_to_embed], input_type="passage")
    latency_ms = int((time.perf_counter() - t0) * 1000)
    vec = result.vectors[0]

    # Persist back so future calls skip re-embedding, and remember which space it is in.
    ticket.embedding = vec
    ticket.embedding_model = model
    ticket.embedding_updated_at = datetime.now(UTC)
    await session.flush()

    # Record cost.
    await mc_repo.record(
        session,
        org_id=org_id,
        ticket_id=ticket_id,
        purpose="embedding",
        provider=_provider_name(result.model),
        model=result.model,
        input_tokens=result.input_tokens,
        output_tokens=0,
        cost_usd=result.cost_usd,
        latency_ms=latency_ms,
    )

    return vec


# --------------------------------------------------------------------------- #
# cosine candidate search
# --------------------------------------------------------------------------- #

@dataclass
class _Candidate:
    ticket_id: UUID
    subject: str
    status: str
    similarity: float
    resolved_at: datetime | None
    assignee_id: UUID | None


def _scope_clause(scope: TicketScope | None) -> tuple[str, dict[str, object]]:
    """SQL fragment for the ticket-visibility rule, or ``("", {})`` when unrestricted.

    Mirrors `policy.can_view_ticket` in raw SQL, because this query bypasses the ORM
    (pgvector ordering). Placeholders are numbered, matching the `status IN (...)`
    pattern above, so asyncpg never has to infer a list type.
    """
    if scope is None or scope.all_departments:
        return "", {}
    department_ids = sorted(str(department_id) for department_id in scope.department_ids)
    params: dict[str, object] = {
        f"d{i}": department_id for i, department_id in enumerate(department_ids)
    }
    visible = ["department_id IS NULL"]
    if department_ids:
        placeholders = ", ".join(f":d{i}" for i in range(len(department_ids)))
        visible.append(f"department_id IN ({placeholders})")
    if scope.viewer_id is not None:
        visible.append("assignee_id = :viewer_id")
        params["viewer_id"] = scope.viewer_id
    return f"AND ({' OR '.join(visible)})", params


async def _cosine_candidates(
    session: AsyncSession,
    *,
    org_id: UUID,
    source_ticket_id: UUID,
    query_vec: list[float],
    statuses: tuple[str, ...],
    limit: int,
    model: str,
    scope: TicketScope | None = None,
) -> list[_Candidate]:
    """Return tickets ordered by cosine similarity (pgvector <=> operator).

    Only tickets embedded by ``model`` are compared; a ticket still holding an older
    model's vector is skipped until it is re-embedded (it is, the next time it is opened).

    `scope` is applied in the `WHERE` clause — before the `LIMIT` and therefore
    before the verification Decision call — so an out-of-department ticket is
    never offered as a duplicate (plan §4.4).
    """
    if not statuses:
        return []

    vec_literal = "[" + ",".join(str(v) for v in query_vec) + "]"
    status_placeholders = ", ".join(f":s{i}" for i in range(len(statuses)))
    scope_sql, scope_params = _scope_clause(scope)

    sql = text(
        f"""
        SELECT
            id,
            subject,
            status,
            resolved_at,
            assignee_id,
            1 - (embedding <=> CAST(:qvec AS vector)) AS similarity
        FROM tickets
        WHERE
            org_id = :org_id
            AND id != :source_id
            AND embedding IS NOT NULL
            AND embedding_model = :model
            AND status IN ({status_placeholders})
            {scope_sql}
        ORDER BY embedding <=> CAST(:qvec AS vector)
        LIMIT :lim
        """
    )

    params: dict[str, object] = {
        "qvec": vec_literal,
        "org_id": org_id,
        "source_id": source_ticket_id,
        "model": model,
        "lim": limit,
        **scope_params,
    }
    for i, s in enumerate(statuses):
        params[f"s{i}"] = s

    rows = (await session.execute(sql, params)).all()
    return [
        _Candidate(
            ticket_id=UUID(str(row[0])),
            subject=str(row[1]),
            status=str(row[2]),
            resolved_at=row[3],
            assignee_id=UUID(str(row[4])) if row[4] else None,
            similarity=float(row[5]),
        )
        for row in rows
    ]


# --------------------------------------------------------------------------- #
# prior resolution lookup
# --------------------------------------------------------------------------- #

async def _prior_resolution(
    session: AsyncSession,
    ticket_id: UUID,
) -> tuple[str | None, list[str]]:
    """Return (resolution_text, citations) for a resolved ticket.

    Prefers accepted suggestion answer; falls back to last public agent message.
    """
    # Check for accepted suggestion.
    suggestion_row = (
        await session.execute(
            select(Suggestion)
            .where(
                Suggestion.ticket_id == ticket_id,
                Suggestion.status == "accepted",
            )
            .order_by(Suggestion.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if suggestion_row is not None:
        answer = suggestion_row.edited_answer or suggestion_row.answer
        citations: list[str] = []
        if isinstance(suggestion_row.citations, list):
            citations = [str(c) for c in suggestion_row.citations]
        return answer, citations

    # Fall back to last public agent/owner message.
    message_row = (
        await session.execute(
            select(TicketMessage)
            .where(
                TicketMessage.ticket_id == ticket_id,
                TicketMessage.is_internal.is_(False),
                TicketMessage.role.in_(["agent", "owner"]),
            )
            .order_by(TicketMessage.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if message_row is not None:
        return message_row.body, []

    return None, []


# --------------------------------------------------------------------------- #
# Decision verification
# --------------------------------------------------------------------------- #

async def _verify_candidates(
    session: AsyncSession,
    source_subject: str,
    source_body: str,
    candidates: list[_Candidate],
    *,
    org_id: UUID,
    source_ticket_id: UUID,
) -> dict[UUID, bool]:
    """Run ONE Decision call for all candidates.

    Returns mapping ticket_id -> verified (True/False).
    Uses noul question type, one per candidate keyed dup_0..dup_N.
    """
    if not candidates:
        return {}

    questions: list[DecisionQuestion] = []
    for i, _cand in enumerate(candidates):
        questions.append(
            DecisionQuestion(
                key=f"dup_{i}",
                type="noul",
                instructions=(
                    "Do these two tickets describe the same underlying customer problem, "
                    "not just similar words or topic area?"
                ),
                true_description=(
                    "Same root cause, same failure mode. A resolution to one would "
                    "directly resolve the other."
                ),
                false_description=(
                    "Different problems that share surface vocabulary. "
                    "Example: 'payment failed' vs 'payment refunded' are both billing "
                    "but are operationally distinct."
                ),
                criteria=None,
            )
        )

    # Interleave source + candidate text so the model sees pairs.
    text_parts = [
        f"Source ticket subject: {source_subject}",
        f"Source ticket body: {source_body}",
    ]
    for i, cand in enumerate(candidates):
        text_parts.append(f"Candidate {i} subject: {cand.subject}")

    # Redact PII before every model call (PLAN.md §12).
    if get_settings().pii_redaction_enabled:
        redacted_parts: list[str] = []
        dedupe_pii_count = 0
        for part in text_parts:
            redacted_part, records = redact_pii(part)
            redacted_parts.append(redacted_part)
            dedupe_pii_count += len(records)
        text_parts = redacted_parts
        if dedupe_pii_count:
            logger.info(
                "dedupe: redacted %d PII entities before decision call for "
                "ticket %s",
                dedupe_pii_count,
                source_ticket_id,
            )

    provider = await get_decision_provider(session, org_id)
    t0 = time.perf_counter()
    try:
        result = await provider.decide(text_parts=text_parts, questions=questions)
        latency_ms = int((time.perf_counter() - t0) * 1000)

        # Record the decision call cost.
        await mc_repo.record(
            session,
            org_id=org_id,
            ticket_id=source_ticket_id,
            purpose="dedupe",
            provider=_provider_name(result.model),
            model=result.model,
            input_tokens=result.input_tokens,
            output_tokens=0,
            cost_usd=result.cost_usd,
            latency_ms=latency_ms,
        )

        verified: dict[UUID, bool] = {}
        for i, cand in enumerate(candidates):
            key = f"dup_{i}"
            answer: DecisionAnswer | None = result.answers.get(key)
            if answer is None:
                verified[cand.ticket_id] = False
            else:
                p = answer.probability if answer.probability is not None else 0.0
                verified[cand.ticket_id] = p >= 0.5
        return verified
    except Exception as exc:
        logger.warning(
            "dedupe: Decision provider failed for ticket %s (%s); "
            "returning all candidates as unverified",
            source_ticket_id,
            exc,
        )
        return {cand.ticket_id: False for cand in candidates}


# --------------------------------------------------------------------------- #
# public entry point
# --------------------------------------------------------------------------- #

async def related_tickets(
    session: AsyncSession,
    *,
    org_id: UUID,
    ticket: Ticket,
    statuses: tuple[str, ...] = ("open", "resolved"),
    limit: int = 5,
    verify: bool = True,
    scope: TicketScope | None = None,
) -> list[RelatedTicket]:
    """Find related/duplicate tickets for one source ticket.

    Parameters
    ----------
    session:
        Active async session.
    org_id:
        Owning org -- every query is scoped to this org.
    ticket:
        The source ticket ORM object.
    statuses:
        Only candidates with these statuses are considered.
    limit:
        Maximum entries to return (after verification filtering).
    verify:
        When True, run a Decision call to confirm same underlying problem.
        Set False only in tests that want to skip the Decision call.

    Returns
    -------
    list[RelatedTicket]
        Candidates above the cosine threshold, verified flag set.
        Unverified candidates are still included (UI shows "similar").
    """
    settings = get_settings()
    source_ticket_id = ticket.id

    # 1. Ensure the source ticket has an embedding from the current model (passage mode).
    model = await _current_embedding_model(session, org_id)
    passage_vec = await _ensure_ticket_embedding(
        session, ticket, org_id=org_id, ticket_id=source_ticket_id, model=model
    )

    # 2. Cosine search -- over-fetch 3x for re-ranking.
    over_fetch = limit * 3
    candidates = await _cosine_candidates(
        session,
        org_id=org_id,
        source_ticket_id=source_ticket_id,
        query_vec=passage_vec,
        statuses=statuses,
        limit=over_fetch,
        model=model,
        scope=scope,
    )

    # 3. Filter by threshold and dedupe by id.
    threshold = settings.duplicate_cosine_threshold
    seen: set[UUID] = set()
    filtered: list[_Candidate] = []
    for c in candidates:
        if c.similarity < threshold:
            continue
        if c.ticket_id in seen:
            continue
        seen.add(c.ticket_id)
        filtered.append(c)

    if not filtered:
        return []

    # Cap to limit after threshold filter.
    top = filtered[:limit]

    # 4. ONE Decision call for all candidates.
    verified_map: dict[UUID, bool] = {}
    if verify and top:
        verified_map = await _verify_candidates(
            session,
            source_subject=ticket.subject,
            source_body=ticket.body,
            candidates=top,
            org_id=org_id,
            source_ticket_id=source_ticket_id,
        )
    else:
        for c in top:
            verified_map[c.ticket_id] = False

    # 5. Build result objects.
    output: list[RelatedTicket] = []
    resolved_statuses = frozenset({"resolved", "closed"})

    for cand in top:
        is_verified = verified_map.get(cand.ticket_id, False)
        prior_res: str | None = None
        citations: list[str] = []
        if cand.status in resolved_statuses:
            prior_res, citations = await _prior_resolution(session, cand.ticket_id)

        output.append(
            RelatedTicket(
                ticket_id=cand.ticket_id,
                subject=cand.subject,
                status=cand.status,
                similarity=round(cand.similarity, 6),
                verified=is_verified,
                prior_resolution=prior_res,
                citations=citations,
                resolved_at=cand.resolved_at,
            )
        )

    return output
