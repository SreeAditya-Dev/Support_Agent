"""Analytics endpoints (Weeks 3 and 5).

GET /analytics/routing -- owner/agent only, org-scoped, optional time window.
GET /analytics/costs  -- owner/agent only, org-scoped, optional time window.
GET /analytics/summary -- owner/agent only, outcome metrics per ticket.
GET /analytics/feedback -- owner/agent only, org-scoped, optional time window.

Everything is aggregated in SQL: the endpoints run on dashboard load, so
hydrating one ORM row per decision/call would not scale.

p95 uses the nearest-rank method over the `latency_ms` column only -- a narrow
integer column rather than whole rows.
"""

from __future__ import annotations

import math
from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import Select, func, or_, select

from app.api.deps import CurrentUser, DbSession
from app.domain.models import (
    Escalation,
    Feedback,
    ModelCall,
    RoutingDecision,
    Suggestion,
    Ticket,
    TicketMessage,
)
from app.domain.schemas import (
    AnalyticsSummaryResponse,
    CostAnalyticsResponse,
    CostBreakdownItem,
    FeedbackAnalyticsResponse,
    FeedbackBreakdownItem,
    FeedbackWeekItem,
    RoutingAnalyticsResponse,
    RoutingBandCounts,
    RoutingTeamStat,
)
from app.services.permissions import AGENT, OWNER, REQUESTER

router = APIRouter(tags=["analytics"])

# `probabilities->>'decision'` as a reusable SQL expression.
_BAND = RoutingDecision.probabilities["decision"].astext


def _p95(values: list[float]) -> float:
    """Return the 95th-percentile of *values* (nearest-rank method)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = math.ceil(0.95 * len(ordered)) - 1
    return ordered[max(index, 0)]


@router.get("/analytics/routing", response_model=RoutingAnalyticsResponse)
async def routing_analytics(
    user: CurrentUser,
    db: DbSession,
    from_: datetime | None = Query(default=None, alias="from"),  # noqa: B008
    to: datetime | None = Query(default=None),  # noqa: B008
) -> RoutingAnalyticsResponse:
    """Routing accuracy, band distribution, latency and cost analytics.

    Scoped to the caller's org; requesters receive 403.
    """
    if user.role == REQUESTER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Routing analytics are only available to agents and owners",
        )

    def scoped(statement: Select[Any]) -> Select[Any]:
        """Constrain a statement to this org (and the optional window)."""
        statement = statement.join(Ticket, Ticket.id == RoutingDecision.ticket_id).where(
            Ticket.org_id == user.org_id
        )
        if from_ is not None:
            statement = statement.where(RoutingDecision.created_at >= from_)
        if to is not None:
            statement = statement.where(RoutingDecision.created_at <= to)
        return statement

    # --- scalars ------------------------------------------------------------- #
    totals_row = (
        await db.execute(
            scoped(
                select(
                    func.count(RoutingDecision.id),
                    func.avg(RoutingDecision.confidence),
                    func.sum(RoutingDecision.cost_usd),
                ).select_from(RoutingDecision)
            )
        )
    ).one()

    total = int(totals_row[0] or 0)
    avg_confidence = float(totals_row[1] or 0.0)
    total_cost = float(totals_row[2] or Decimal("0"))

    # --- band distribution ---------------------------------------------------- #
    # Rows written before Week 3 carry no `decision` key; treat them as `review`
    # so the three bands always sum to `total`.
    band_expr = func.coalesce(_BAND, "review")
    band_rows = (
        await db.execute(
            scoped(
                select(band_expr.label("band"), func.count(RoutingDecision.id)).select_from(
                    RoutingDecision
                )
            ).group_by(band_expr)
        )
    ).all()

    bands = RoutingBandCounts()
    for band, count in band_rows:
        if band == "auto":
            bands.auto += int(count)
        elif band == "human":
            bands.human += int(count)
        else:
            bands.review += int(count)

    # --- per-team spread ------------------------------------------------------ #
    team_expr = func.coalesce(RoutingDecision.predicted_team, "unknown")
    team_rows = (
        await db.execute(
            scoped(
                select(
                    team_expr.label("team"),
                    func.count(RoutingDecision.id),
                    func.avg(RoutingDecision.confidence),
                ).select_from(RoutingDecision)
            )
            .group_by(team_expr)
            .order_by(func.count(RoutingDecision.id).desc())
        )
    ).all()

    by_team = [
        RoutingTeamStat(
            team=str(team),
            count=int(count),
            avg_confidence=round(float(avg or 0.0), 4),
        )
        for team, count, avg in team_rows
    ]

    # --- p95 over the latency column only ------------------------------------- #
    latency_rows = (
        await db.execute(
            scoped(
                select(RoutingDecision.latency_ms).select_from(RoutingDecision)
            ).where(RoutingDecision.latency_ms.is_not(None))
        )
    ).scalars()
    p95_ms = _p95([float(value) for value in latency_rows if value is not None])

    # Every decision that did not auto-route is one a human had to see.
    low_confidence_rate = (total - bands.auto) / total if total else 0.0
    cost_per_1k = (total_cost / total * 1000) if total else 0.0

    return RoutingAnalyticsResponse(
        total=total,
        bands=bands,
        low_confidence_rate=round(low_confidence_rate, 4),
        avg_confidence=round(avg_confidence, 4) if total else None,
        p95_latency_ms=round(p95_ms, 2),
        total_cost_usd=round(total_cost, 8),
        cost_per_1k=round(cost_per_1k, 6),
        by_team=by_team,
        window={
            "from": from_.isoformat() if from_ is not None else None,
            "to": to.isoformat() if to is not None else None,
        },
    )


# --------------------------------------------------------------------------- #
# Outcome summary (PLAN §2.1)
# --------------------------------------------------------------------------- #

@router.get("/analytics/summary", response_model=AnalyticsSummaryResponse)
async def summary_analytics(
    user: CurrentUser,
    db: DbSession,
    from_: datetime | None = Query(default=None, alias="from"),  # noqa: B008
    to: datetime | None = Query(default=None),  # noqa: B008
) -> AnalyticsSummaryResponse:
    """Outcome metrics over the org's tickets created in the optional window.

    - deflection: accepted AI suggestion and never escalated / all tickets.
    - containment: AI-touched tickets never escalated / AI-touched tickets.
    - human touch: escalated or with a rejected suggestion / all tickets.
    - time to first response: median seconds from creation to the first public
      owner/agent message.
    Scoped to the caller's org; requesters receive 403.
    """
    if user.role == REQUESTER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Summary analytics are only available to agents and owners",
        )

    window: list[Any] = [Ticket.org_id == user.org_id]
    if from_ is not None:
        window.append(Ticket.created_at >= from_)
    if to is not None:
        window.append(Ticket.created_at <= to)

    ai_ids = select(Suggestion.ticket_id).where(Suggestion.org_id == user.org_id)
    accepted_ids = ai_ids.where(Suggestion.status == "accepted")
    rejected_ids = ai_ids.where(Suggestion.status == "rejected")
    escalated_ids = select(Escalation.ticket_id).where(Escalation.org_id == user.org_id)

    async def count(*conditions: Any) -> int:
        result = await db.execute(select(func.count(Ticket.id)).where(*window, *conditions))
        return int(result.scalar_one() or 0)

    total = await count()
    ai = await count(Ticket.id.in_(ai_ids))
    contained_ai = await count(Ticket.id.in_(ai_ids), Ticket.id.not_in(escalated_ids))
    deflected = await count(Ticket.id.in_(accepted_ids), Ticket.id.not_in(escalated_ids))
    human = await count(
        or_(Ticket.id.in_(escalated_ids), Ticket.id.in_(rejected_ids))
    )

    # Per-ticket first agent reply in seconds, then the median across tickets.
    first_reply = (
        select(
            func.date_part(
                "epoch", func.min(TicketMessage.created_at) - Ticket.created_at
            ).label("secs")
        )
        .select_from(TicketMessage)
        .join(Ticket, Ticket.id == TicketMessage.ticket_id)
        .where(
            *window,
            TicketMessage.is_internal.is_(False),
            TicketMessage.role.in_((OWNER, AGENT)),
        )
        .group_by(TicketMessage.ticket_id, Ticket.created_at)
        .subquery()
    )
    median = (
        await db.execute(select(func.percentile_cont(0.5).within_group(first_reply.c.secs)))
    ).scalar()

    return AnalyticsSummaryResponse(
        total_tickets=total,
        ai_tickets=ai,
        deflection_rate=round(deflected / total, 4) if total else None,
        containment_rate=round(contained_ai / ai, 4) if ai else None,
        human_touch_rate=round(human / total, 4) if total else None,
        time_to_first_response=round(float(median), 2) if median is not None else None,
        window={
            "from": from_.isoformat() if from_ is not None else None,
            "to": to.isoformat() if to is not None else None,
        },
    )


# --------------------------------------------------------------------------- #
# Cost analytics (Week 5)
# --------------------------------------------------------------------------- #

@router.get("/analytics/costs", response_model=CostAnalyticsResponse)
async def cost_analytics(
    user: CurrentUser,
    db: DbSession,
    from_: datetime | None = Query(default=None, alias="from"),  # noqa: B008
    to: datetime | None = Query(default=None),  # noqa: B008
) -> CostAnalyticsResponse:
    """Cost per ticket, per model, per purpose analytics.

    Scoped to the caller's org; requesters receive 403.
    ``cost_per_ticket`` is null (not 0) when no model calls have a ticket_id.
    """
    if user.role == REQUESTER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cost analytics are only available to agents and owners",
        )

    def _scoped(stmt: Any) -> Any:
        stmt = stmt.where(ModelCall.org_id == user.org_id)
        if from_ is not None:
            stmt = stmt.where(ModelCall.created_at >= from_)
        if to is not None:
            stmt = stmt.where(ModelCall.created_at <= to)
        return stmt

    # Total cost + distinct tickets with any call.
    totals = (
        await db.execute(
            _scoped(
                select(
                    func.sum(ModelCall.cost_usd),
                    func.count(func.distinct(ModelCall.ticket_id)).filter(
                        ModelCall.ticket_id.is_not(None)
                    ),
                    func.count(ModelCall.id),
                ).select_from(ModelCall)
            )
        )
    ).one()

    total_cost = float(totals[0] or Decimal("0"))
    distinct_tickets = int(totals[1] or 0)
    total_calls = int(totals[2] or 0)
    cost_per_ticket: float | None = (total_cost / distinct_tickets) if distinct_tickets else None

    # By purpose breakdown.
    purpose_rows = (
        await db.execute(
            _scoped(
                select(
                    ModelCall.purpose,
                    func.count(ModelCall.id),
                    func.sum(ModelCall.input_tokens),
                    func.sum(ModelCall.output_tokens),
                    func.sum(ModelCall.cost_usd),
                ).select_from(ModelCall)
            )
            .group_by(ModelCall.purpose)
            .order_by(func.sum(ModelCall.cost_usd).desc())
        )
    ).all()

    by_purpose = [
        CostBreakdownItem(
            label=str(row[0]),
            calls=int(row[1] or 0),
            input_tokens=int(row[2] or 0),
            output_tokens=int(row[3] or 0),
            cost_usd=float(row[4] or Decimal("0")),
        )
        for row in purpose_rows
    ]

    # By model breakdown.
    model_rows = (
        await db.execute(
            _scoped(
                select(
                    ModelCall.model,
                    func.count(ModelCall.id),
                    func.sum(ModelCall.input_tokens),
                    func.sum(ModelCall.output_tokens),
                    func.sum(ModelCall.cost_usd),
                ).select_from(ModelCall)
            )
            .group_by(ModelCall.model)
            .order_by(func.sum(ModelCall.cost_usd).desc())
        )
    ).all()

    by_model = [
        CostBreakdownItem(
            label=str(row[0]),
            calls=int(row[1] or 0),
            input_tokens=int(row[2] or 0),
            output_tokens=int(row[3] or 0),
            cost_usd=float(row[4] or Decimal("0")),
        )
        for row in model_rows
    ]

    return CostAnalyticsResponse(
        total_cost_usd=round(total_cost, 8),
        total_calls=total_calls,
        tickets_with_calls=distinct_tickets,
        cost_per_ticket=round(cost_per_ticket, 8) if cost_per_ticket is not None else None,
        by_purpose=by_purpose,
        by_model=by_model,
        window={
            "from": from_.isoformat() if from_ is not None else None,
            "to": to.isoformat() if to is not None else None,
        },
    )


# --------------------------------------------------------------------------- #
# Feedback analytics (PLAN §6.7 weekly report data)
# --------------------------------------------------------------------------- #

@router.get("/analytics/feedback", response_model=FeedbackAnalyticsResponse)
async def feedback_analytics(
    user: CurrentUser,
    db: DbSession,
    from_: datetime | None = Query(default=None, alias="from"),  # noqa: B008
    to: datetime | None = Query(default=None),  # noqa: B008
) -> FeedbackAnalyticsResponse:
    """Suggestion feedback analytics (PLAN §6.7 weekly report data).

    Accept/edit/reject totals and rates, reject reason-code breakdown, and
    per-week counts. Scoped to the caller's org; requesters receive 403.
    Rates are null (not 0) when the window has no feedback rows.
    """
    if user.role == REQUESTER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Feedback analytics are only available to agents and owners",
        )

    def _scoped(stmt: Any) -> Any:
        stmt = stmt.where(Feedback.org_id == user.org_id)
        if from_ is not None:
            stmt = stmt.where(Feedback.created_at >= from_)
        if to is not None:
            stmt = stmt.where(Feedback.created_at <= to)
        return stmt

    # Totals in one query: overall plus the three actions via FILTER.
    totals = (
        await db.execute(
            _scoped(
                select(
                    func.count(Feedback.id),
                    func.count(Feedback.id).filter(Feedback.action == "accept"),
                    func.count(Feedback.id).filter(Feedback.action == "edit"),
                    func.count(Feedback.id).filter(Feedback.action == "reject"),
                ).select_from(Feedback)
            )
        )
    ).one()

    total = int(totals[0] or 0)
    accept = int(totals[1] or 0)
    edit = int(totals[2] or 0)
    reject = int(totals[3] or 0)

    # Reject reason-code breakdown (null reason codes count as "other").
    reason_expr = func.coalesce(Feedback.reason_code, "other")
    reason_rows = (
        await db.execute(
            _scoped(
                select(
                    reason_expr.label("reason_code"),
                    func.count(Feedback.id),
                ).select_from(Feedback)
            )
            .where(Feedback.action == "reject")
            .group_by(reason_expr)
            .order_by(func.count(Feedback.id).desc())
        )
    ).all()

    by_reason_code = [
        FeedbackBreakdownItem(label=str(row[0]), count=int(row[1] or 0))
        for row in reason_rows
    ]

    # Per-week counts (week = Monday, per Postgres date_trunc).
    week_expr = func.date_trunc("week", Feedback.created_at)
    week_rows = (
        await db.execute(
            _scoped(
                select(
                    week_expr.label("week"),
                    func.count(Feedback.id).filter(Feedback.action == "accept"),
                    func.count(Feedback.id).filter(Feedback.action == "edit"),
                    func.count(Feedback.id).filter(Feedback.action == "reject"),
                ).select_from(Feedback)
            )
            .group_by(week_expr)
            .order_by(week_expr.asc())
        )
    ).all()

    weekly = [
        FeedbackWeekItem(
            week=row[0].date().isoformat(),
            accept=int(row[1] or 0),
            edit=int(row[2] or 0),
            reject=int(row[3] or 0),
        )
        for row in week_rows
    ]

    return FeedbackAnalyticsResponse(
        total=total,
        accept=accept,
        edit=edit,
        reject=reject,
        accept_rate=round(accept / total, 4) if total else None,
        edit_rate=round(edit / total, 4) if total else None,
        reject_rate=round(reject / total, 4) if total else None,
        by_reason_code=by_reason_code,
        weekly=weekly,
        window={
            "from": from_.isoformat() if from_ is not None else None,
            "to": to.isoformat() if to is not None else None,
        },
    )
