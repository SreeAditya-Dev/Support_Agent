"""Suggestion persistence queries — always org-scoped."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import Suggestion, Ticket


async def create_suggestion(
    session: AsyncSession,
    *,
    ticket_id: UUID,
    org_id: UUID,
    answer: str | None,
    citations: list[str],
    confidence: float | None,
    groundedness: float | None,
    model: str | None,
    status: str = "pending",
    requested_by: UUID | None = None,
) -> Suggestion:
    """Insert and flush; caller commits via the FastAPI ``get_db`` lifecycle."""
    suggestion = Suggestion(
        ticket_id=ticket_id,
        org_id=org_id,
        answer=answer,
        citations=citations,
        confidence=confidence,
        groundedness=groundedness,
        model=model,
        status=status,
        requested_by=requested_by,
    )
    session.add(suggestion)
    await session.flush()
    return suggestion


async def get_suggestion(
    session: AsyncSession,
    *,
    org_id: UUID,
    suggestion_id: UUID,
) -> Suggestion | None:
    """Fetch by id; always cross-checks org_id via a join on the parent ticket."""
    return (
        await session.execute(
            select(Suggestion)
            .join(Ticket, Ticket.id == Suggestion.ticket_id)
            .where(
                Ticket.org_id == org_id,
                Suggestion.id == suggestion_id,
            )
        )
    ).scalar_one_or_none()


async def list_for_ticket(
    session: AsyncSession,
    *,
    org_id: UUID,
    ticket_id: UUID,
) -> list[Suggestion]:
    """Return all suggestions for one ticket, newest first, org-scoped."""
    rows = await session.execute(
        select(Suggestion)
        .join(Ticket, Ticket.id == Suggestion.ticket_id)
        .where(
            Ticket.org_id == org_id,
            Suggestion.ticket_id == ticket_id,
        )
        .order_by(Suggestion.created_at.desc())
    )
    return list(rows.scalars())
