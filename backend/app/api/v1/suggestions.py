"""Suggestion endpoints: generate, accept, reject.

Paths (all under /api/v1):
  POST /tickets/{ticket_id}/suggestions          - generate (owner/agent only)
  POST /suggestions/{suggestion_id}/accept       - accept with optional edit
  POST /suggestions/{suggestion_id}/reject       - reject with reason code

SSE streaming:
  POST /tickets/{ticket_id}/suggestions?stream=true
  emits: event: status (retrieving / generating / validating)
         event: suggestion (final JSON)
         then closes.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import StreamingResponse

from app.api.deps import CurrentUser, DbSession, RetrievalScopeDep, TicketScopeDep
from app.api.v1.visibility import visible_ticket
from app.domain.models import Ticket as TicketModel
from app.domain.models import TicketMessage
from app.domain.schemas import (
    AcceptSuggestionRequest,
    GenerateSuggestionRequest,
    RejectSuggestionRequest,
    SuggestionRead,
)
from app.repositories import feedback as feedback_repo
from app.repositories import suggestions as suggestions_repo
from app.repositories import tickets as tickets_repo
from app.services.answering import _safe_suggest
from app.services.policy import RetrievalScope

logger = logging.getLogger(__name__)

router = APIRouter(tags=["suggestions"])

_AGENT_ROLES = frozenset({"owner", "agent"})


def _require_agent(role: str) -> None:
    """Raise 403 when the caller is a requester."""
    if role not in _AGENT_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only agents and owners can manage suggestions",
        )


def _suggestion_to_schema(s: object) -> SuggestionRead:
    return SuggestionRead.model_validate(s)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def _sse_event(event: str, data: str) -> str:
    """Format one SSE frame (spec: https://html.spec.whatwg.org/multipage/server-sent-events.html)."""
    # Escape embedded newlines in data lines per SSE spec.
    data_lines = "\n".join(f"data: {line}" for line in data.splitlines())
    return f"event: {event}\n{data_lines}\n\n"


_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    # nginx and friends buffer proxied responses by default, which would hold
    # every event until the stream closed.
    "X-Accel-Buffering": "no",
}


async def _stream_suggestion(
    db: DbSession,
    ticket_id: UUID,
    org_id: UUID,
    ticket: TicketModel,
    recent_messages: list[TicketMessage],
    scope: RetrievalScope,
) -> StreamingResponse:
    """Stream real pipeline progress, then the finished suggestion.

    The pipeline runs as a task that pushes events onto a queue; the generator
    drains it. Emitting from inside the pipeline is what makes the stages
    honest — the naive version yielded "generating" before retrieval had even
    started, so the UI showed a progress animation that had no relationship to
    the work.
    """
    queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()

    async def report(stage: str) -> None:
        await queue.put(("status", stage))

    async def run() -> None:
        try:
            suggestion = await _safe_suggest(
                db,
                ticket=ticket,
                recent_messages=recent_messages,
                org_id=org_id,
                on_stage=report,
                scope=scope,
            )
            payload = _suggestion_to_schema(suggestion).model_dump(mode="json")
            await queue.put(("suggestion", json.dumps(payload)))
        except Exception:
            # `_safe_suggest` already escalates its own failures; reaching here
            # means even the fallback failed, so the client gets a clean error
            # frame instead of a truncated stream it would wait on forever.
            logger.exception("suggestion stream failed for ticket %s", ticket_id)
            await queue.put(("error", "Generating the draft failed. Try again."))
        finally:
            await queue.put(("__done__", ""))

    async def _generate() -> AsyncIterator[str]:
        task = asyncio.create_task(run())
        try:
            while True:
                event, data = await queue.get()
                if event == "__done__":
                    return
                yield _sse_event(event, data)
        finally:
            # Client hung up mid-stream: stop the pipeline rather than leaving
            # it to finish against a closed connection.
            if not task.done():
                task.cancel()

    return StreamingResponse(
        _generate(), media_type="text/event-stream", headers=_SSE_HEADERS
    )


# --------------------------------------------------------------------------- #
# generate
# --------------------------------------------------------------------------- #

@router.post(
    "/tickets/{ticket_id}/suggestions",
    response_model=SuggestionRead,
    status_code=status.HTTP_201_CREATED,
)
async def generate_suggestion(
    ticket_id: UUID,
    user: CurrentUser,
    db: DbSession,
    ticket_scope: TicketScopeDep,
    retrieval_scope: RetrievalScopeDep,
    payload: GenerateSuggestionRequest | None = None,
    stream: bool = Query(default=False),
) -> SuggestionRead | StreamingResponse:
    """Generate an AI suggestion for a ticket.

    Requires owner or agent role. Requesters receive 403.
    Pass ?stream=true to receive SSE progress events.

    `retrieval_scope` is the knowledge boundary: every chunk offered to the model,
    and therefore every citable chunk, is filtered to it (plan §4.4).
    """
    _require_agent(user.role)

    ticket = await visible_ticket(db, user, ticket_id, ticket_scope)

    recent_messages = await tickets_repo.list_messages(
        db,
        org_id=user.org_id,
        ticket_id=ticket.id,
        include_internal=False,
    )

    if stream:
        return await _stream_suggestion(
            db,
            ticket_id=ticket_id,
            org_id=user.org_id,
            ticket=ticket,
            recent_messages=recent_messages,
            scope=retrieval_scope,
        )

    suggestion = await _safe_suggest(
        db,
        ticket=ticket,
        recent_messages=recent_messages,
        org_id=user.org_id,
        scope=retrieval_scope,
    )
    return _suggestion_to_schema(suggestion)


# --------------------------------------------------------------------------- #
# accept
# --------------------------------------------------------------------------- #

@router.post(
    "/suggestions/{suggestion_id}/accept",
    response_model=SuggestionRead,
)
async def accept_suggestion(
    suggestion_id: UUID,
    user: CurrentUser,
    db: DbSession,
    payload: AcceptSuggestionRequest | None = None,
) -> SuggestionRead:
    """Accept (and optionally edit) an AI suggestion.

    If ``payload.answer`` is provided the agent-edited text overrides the
    original answer. The final text is appended as a public TicketMessage so
    the requester sees it.
    """
    _require_agent(user.role)

    suggestion = await suggestions_repo.get_suggestion(
        db, org_id=user.org_id, suggestion_id=suggestion_id
    )
    if suggestion is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Suggestion not found"
        )

    if suggestion.status not in ("pending", "escalated"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Suggestion is already {suggestion.status}",
        )

    edited_text: str | None = None
    if payload is not None and payload.answer is not None:
        edited_text = payload.answer.strip() or None

    # The point of accepting is to send something. An escalated suggestion has
    # no answer, so accepting one without an edit would flip the status to
    # `accepted` while posting nothing to the requester — a silent no-op that
    # reads back as success.
    final_text = edited_text if edited_text is not None else suggestion.answer
    if not final_text or not final_text.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This suggestion has no answer to send. Edit it before accepting.",
        )

    action = "edit" if edited_text is not None else "accept"
    suggestion.status = "accepted"
    suggestion.accepted_by = user.id
    suggestion.edited_answer = edited_text
    await db.flush()

    # Append the accepted (or edited) text as a public message so the requester
    # sees it; the draft itself is never delivered directly.
    await tickets_repo.create_message(
        db,
        org_id=user.org_id,
        ticket_id=suggestion.ticket_id,
        author_id=user.id,
        role=user.role,
        body=final_text,
        is_internal=False,
    )

    # Record feedback row for the cost/quality loop.
    # Retrieve org_id from the ticket (suggestions carry org_id directly).
    await feedback_repo.create_feedback(
        db,
        org_id=suggestion.org_id,
        ticket_id=suggestion.ticket_id,
        suggestion_id=suggestion.id,
        actor_id=user.id,
        action=action,
    )

    return _suggestion_to_schema(suggestion)


# --------------------------------------------------------------------------- #
# reject
# --------------------------------------------------------------------------- #

@router.post(
    "/suggestions/{suggestion_id}/reject",
    response_model=SuggestionRead,
)
async def reject_suggestion(
    suggestion_id: UUID,
    payload: RejectSuggestionRequest,
    user: CurrentUser,
    db: DbSession,
) -> SuggestionRead:
    """Reject an AI suggestion with a reason code."""
    _require_agent(user.role)

    suggestion = await suggestions_repo.get_suggestion(
        db, org_id=user.org_id, suggestion_id=suggestion_id
    )
    if suggestion is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Suggestion not found"
        )

    if suggestion.status not in ("pending", "escalated"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Suggestion is already {suggestion.status}",
        )

    suggestion.status = "rejected"
    await db.flush()

    logger.info(
        "suggestion %s rejected by %s: reason_code=%s comment=%r",
        suggestion_id,
        user.id,
        payload.reason_code,
        payload.comment,
    )

    # Record feedback row.
    await feedback_repo.create_feedback(
        db,
        org_id=suggestion.org_id,
        ticket_id=suggestion.ticket_id,
        suggestion_id=suggestion.id,
        actor_id=user.id,
        action="reject",
        reason_code=payload.reason_code.value,
        comment=payload.comment,
    )

    return _suggestion_to_schema(suggestion)
