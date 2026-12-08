from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.routing import build_questions, route_ticket
from app.domain.schemas import RouteRequest

client = TestClient(app)


def test_fake_router_routes_billing() -> None:
    response = client.post(
        "/api/v1/route/preview",
        json={"subject": "Charged twice", "body": "I see two charges on my invoice for this month"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["team"] == "billing"
    assert 0.0 <= body["confidence"] <= 1.0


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
