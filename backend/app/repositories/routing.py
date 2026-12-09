"""Routing decision persistence (append-only audit trail)."""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import RoutingDecision, Ticket


async def record(
    session: AsyncSession,
    *,
    ticket_id: UUID,
    model: str,
    predicted_team: str | None,
    confidence: float | None,
    latency_ms: int | None = None,
    cost_usd: float = 0.0,
    probabilities: dict[str, object] | None = None,
) -> RoutingDecision:
    """Persist one routing decision (append-only).

    ``probabilities`` stores the full evidence envelope: team distribution,
    ``in_scope``, ``severity``, ``churn_risk``, ``margin``, ``decision``
    band, and which fallback stage produced the answer.
    """
    decision = RoutingDecision(
        ticket_id=ticket_id,
        model=model,
        predicted_team=predicted_team,
        confidence=confidence,
        latency_ms=latency_ms,
        cost_usd=Decimal(str(cost_usd)),
        probabilities=probabilities or {},
    )
    session.add(decision)
    await session.flush()
    return decision


async def latest_for_ticket(
    session: AsyncSession,
    *,
    org_id: UUID,
    ticket_id: UUID,
) -> RoutingDecision | None:
    return (
        await session.execute(
            select(RoutingDecision)
            .join(Ticket, Ticket.id == RoutingDecision.ticket_id)
            .where(Ticket.org_id == org_id, RoutingDecision.ticket_id == ticket_id)
            .order_by(RoutingDecision.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
