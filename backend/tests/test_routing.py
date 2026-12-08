from __future__ import annotations

import pytest

from app.domain.schemas import RouteRequest
from app.services.routing import build_questions, route_ticket


@pytest.mark.asyncio
async def test_fake_router_routes_billing() -> None:
    # Service-level: the HTTP surface sits behind auth now (see test_api_integration).
    result = await route_ticket(
        RouteRequest(
            subject="Charged twice",
            body="I see two charges on my invoice for this month",
        )
    )
    assert result.team == "billing"
    assert 0.0 <= result.confidence <= 1.0


@pytest.mark.asyncio
async def test_route_returns_all_answers() -> None:
    result = await route_ticket(
        RouteRequest(subject="Login broken", body="I cannot log in, password reset fails")
    )
    assert result.team == "account"
    assert result.severity is not None
    assert result.in_scope is not None


def test_question_set_is_small_and_has_catch_all() -> None:
    questions = build_questions()
    keys = {q.key for q in questions}
    assert keys == {"team", "in_scope", "severity", "churn_risk"}
    assert "other" in (questions[0].criteria or {})
