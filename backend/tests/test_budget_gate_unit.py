"""The budget gate on model-calling routes, offline (auth and the budget service are stubbed)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.deps import enforce_budget, get_current_user
from app.main import app
from app.services.budget import BudgetExceededError, BudgetStatus

SPENT = BudgetStatus(
    limit_usd=Decimal("50"),
    spent_usd=Decimal("51"),
    remaining_usd=Decimal("-1"),
    percent_used=102.0,
    mode="block",
    exceeded=True,
    warning=True,
)

MODEL_ROUTES = [
    ("post", "/api/v1/route/preview", {"subject": "Hi", "body": "Hello"}),
    ("post", f"/api/v1/tickets/{uuid.uuid4()}/route", None),
    ("post", f"/api/v1/tickets/{uuid.uuid4()}/suggestions", None),
    ("get", f"/api/v1/tickets/{uuid.uuid4()}/related", None),
    ("post", "/api/v1/kb/search", {"query": "refund"}),
    ("post", "/api/v1/kb/documents", {"title": "t", "content": "c"}),
]


@pytest.fixture
def budget_spent() -> Iterator[TestClient]:
    user = SimpleNamespace(id=uuid.uuid4(), org_id=uuid.uuid4(), role="agent", active=True)

    async def spent() -> None:
        raise BudgetExceededError(SPENT)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[enforce_budget] = spent
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.mark.parametrize(("method", "path", "body"), MODEL_ROUTES)
def test_spent_budget_returns_402_before_any_model_work(
    budget_spent: TestClient, method: str, path: str, body: dict | None
) -> None:
    response = getattr(budget_spent, method)(path, **({"json": body} if body else {}))

    assert response.status_code == 402
    assert "budget" in response.json()["detail"].lower()
