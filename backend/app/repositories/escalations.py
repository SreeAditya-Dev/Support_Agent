"""Escalation persistence queries -- always org-scoped."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import Escalation


async def create_escalation(
    session: AsyncSession,
    *,
    org_id: UUID,
    ticket_id: UUID,
    reason: str,
    confidence: float | None = None,
    assigned_to: UUID | None = None,
    sla_due_at: datetime | None = None,
) -> Escalation:
    """Insert one escalation row and flush (does not commit)."""
    row = Escalation(
        org_id=org_id,
        ticket_id=ticket_id,
        reason=reason,
        confidence=confidence,
        assigned_to=assigned_to,
        sla_due_at=sla_due_at,
    )
    session.add(row)
    await session.flush()
    return row


async def get_latest_escalation(
    session: AsyncSession,
    *,
    org_id: UUID,
    ticket_id: UUID,
) -> Escalation | None:
    """Return the most recent escalation for a ticket, if one exists."""
    result = await session.execute(
        select(Escalation)
        .where(Escalation.org_id == org_id, Escalation.ticket_id == ticket_id)
        .order_by(Escalation.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()
