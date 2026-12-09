"""Routing analytics endpoint (Week 3).

GET /analytics/routing — owner/agent only, org-scoped, optional time window.

Everything except the latency percentile is aggregated in SQL: the endpoint runs
on every dashboard load, so hydrating one ORM row per decision would not scale
past a few thousand tickets. The band lives in the `probabilities` JSONB, read
with `->>` so the grouping stays in the database.

p95 uses the nearest-rank method over the `latency_ms` column only — a narrow
integer column rather than whole rows — which keeps the portability of doing the
percentile in Python without the memory cost.
"""

from __future__ import annotations

import math
from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import Select, func, select

from app.api.deps import CurrentUser, DbSession
from app.domain.models import RoutingDecision, Ticket
from app.domain.schemas import (
    RoutingAnalyticsResponse,
    RoutingBandCounts,
    RoutingTeamStat,
)
from app.services.permissions import REQUESTER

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
