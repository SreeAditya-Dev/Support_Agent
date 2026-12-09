"""Feedback persistence queries -- always org-scoped."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import Feedback, Ticket


async def create_feedback(
    session: AsyncSession,
    *,
    org_id: UUID,
    ticket_id: UUID,
    suggestion_id: UUID | None,
    actor_id: UUID | None,
    action: str,
    reason_code: str | None = None,
    comment: str | None = None,
) -> Feedback:
    """Insert one feedback row and flush (does not commit)."""
    row = Feedback(
        org_id=org_id,
        ticket_id=ticket_id,
        suggestion_id=suggestion_id,
        actor_id=actor_id,
        action=action,
        reason_code=reason_code,
        comment=comment,
    )
    session.add(row)
    await session.flush()
    return row


async def list_for_ticket(
    session: AsyncSession,
    *,
    org_id: UUID,
    ticket_id: UUID,
) -> list[Feedback]:
    """Return all feedback rows for one ticket, newest first, org-scoped."""
    rows = await session.execute(
        select(Feedback)
        .join(Ticket, Ticket.id == Feedback.ticket_id)
        .where(
            Ticket.org_id == org_id,
            Feedback.ticket_id == ticket_id,
        )
        .order_by(Feedback.created_at.desc())
    )
    return list(rows.scalars())
