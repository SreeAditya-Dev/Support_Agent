"""Routing service — the L2 layer of the model ladder.

One Decision call, 4–6 atomic questions, no generation. The taxonomy lives in
the DB per org; this module takes the descriptions as input so it stays
tenant-agnostic and unit-testable.
"""

from __future__ import annotations

from app.core.config import get_settings
from app.domain.schemas import RouteRequest, RouteResponse
from app.providers.base import DecisionQuestion
from app.providers.registry import get_decision_provider

DEFAULT_TEAMS: dict[str, str] = {
    "technical": "Bugs, errors, integrations, API, performance.",
    "billing": "Payments, invoices, refunds, subscriptions, pricing.",
    "account": "Login, password, profile, permissions, deletion.",
    "shipping_ops": "Delivery, tracking, returns, address changes.",
    "sales": "Pre-sales, demos, quotes, partnerships.",
    "other": "Anything outside the categories above.",
}

SEVERITY_LEVELS = ["Cosmetic", "Workaround available", "Fully blocked"]
CHURN_LEVELS = ["None", "Mild frustration", "Mentions alternatives", "Threatens to cancel"]


def build_questions(teams: dict[str, str] | None = None) -> list[DecisionQuestion]:
    teams = teams or DEFAULT_TEAMS
    return [
        DecisionQuestion(
            key="team",
            type="choice",
            instructions="Which team should handle this request?",
            criteria=teams,
        ),
        DecisionQuestion(
            key="in_scope",
            type="noul",
            instructions=(
                "Is this a support request for this product, not spam or an unrelated message?"
            ),
            true_description="A real customer asking for help with this product.",
            false_description="Spam, marketing, or an unrelated message.",
        ),
        DecisionQuestion(
            key="severity",
            type="score",
            instructions="How blocked is the customer?",
            criteria=SEVERITY_LEVELS,
        ),
        DecisionQuestion(
            key="churn_risk",
            type="score",
            instructions="How likely is the customer to churn if unresolved?",
            criteria=CHURN_LEVELS,
        ),
    ]


async def route_ticket(request: RouteRequest) -> RouteResponse:
    settings = get_settings()
    provider = get_decision_provider()

    text_parts = [f"Subject: {request.subject}", request.body]
    if request.customer_tier:
        text_parts.append(f"Customer tier: {request.customer_tier}")
    if request.product:
        text_parts.append(f"Product: {request.product}")

    result = await provider.decide(
        text_parts=text_parts,
        questions=build_questions(),
    )

    team_answer = result.answers["team"]
    in_scope = result.answers["in_scope"].probability
    confidence = team_answer.confidence

    # Thresholds (PLAN.md §5.3). Advisory only — never execute actions here.
    needs_review = (
        confidence < settings.auto_route_confidence
        or (in_scope is not None and in_scope < 0.8)
    )

    return RouteResponse(
        team=team_answer.choice or "other",
        confidence=confidence,
        needs_review=needs_review,
        severity=result.answers["severity"].score,
        churn_risk=result.answers["churn_risk"].score,
        in_scope=in_scope,
        model=result.model,
        latency_ms=result.latency_ms,
        cost_usd=result.cost_usd,
    )
