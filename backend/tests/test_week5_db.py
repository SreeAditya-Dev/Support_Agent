"""HTTP + Postgres integration tests for Week 5.

Gated: set ``RUN_DB_TESTS=1``.
Every test runs inside a rolled-back transaction (same fixture pattern as
test_suggestions_db.py), so nothing survives a run.

Covers:
- GET /tickets/{id}/related: requester 403, cross-org 404, self-match excluded
- POST /tickets/{id}/escalate: creates row + internal message, status -> escalated,
  summary not visible to requester, cross-org 404, requester 403
- Feedback rows written on accept and reject (GET /tickets/{id} exposes them)
- GET /analytics/costs: owner 200 / requester 403 / org isolation
- model_calls gains a routing row after POST /tickets/{id}/route
- model_calls gains an embedding row after POST /tickets/{id}/suggestions
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db
from app.core.config import get_settings
from app.core.db import build_engine, normalize_url, reset_scope
from app.main import app

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_DB_TESTS") != "1",
    reason="Postgres integration tests are opt-in: set RUN_DB_TESTS=1",
)

PASSWORD = "correct-horse-battery-staple"
ClientFactory = Callable[[], Awaitable[AsyncClient]]


# --------------------------------------------------------------------------- #
# fixture
# --------------------------------------------------------------------------- #

@pytest.fixture
async def api() -> AsyncIterator[ClientFactory]:
    settings = get_settings()
    raw_url = settings.test_database_url or settings.database_url
    engine = build_engine(normalize_url(raw_url))
    connection = await engine.connect()
    transaction = await connection.begin()
    session = AsyncSession(
        bind=connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    async def _override() -> AsyncIterator[AsyncSession]:
        await reset_scope(session)  # requests share one outer txn; drop prior role switch
        yield session

    app.dependency_overrides[get_db] = _override
    transport = ASGITransport(app=app)

    async with AsyncExitStack() as stack:

        async def make() -> AsyncClient:
            return await stack.enter_async_context(
                AsyncClient(transport=transport, base_url="http://test")
            )

        try:
            yield make
        finally:
            app.dependency_overrides.clear()
            await session.close()
            await transaction.rollback()
            await connection.close()
            await engine.dispose()


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

async def _register(api: ClientFactory, *, org_name: str, email: str) -> AsyncClient:
    client = await api()
    r = await client.post(
        "/api/v1/auth/register",
        json={"org_name": org_name, "email": email, "password": PASSWORD, "name": "Owner"},
    )
    assert r.status_code == 201, r.text
    return client


async def _login(api: ClientFactory, *, email: str) -> AsyncClient:
    client = await api()
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return client


async def _add_user(owner: AsyncClient, *, email: str, role: str) -> dict:
    r = await owner.post(
        "/api/v1/admin/users",
        json={"email": email, "password": PASSWORD, "name": "Teammate", "role": role},
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _create_ticket(client: AsyncClient, *, subject: str = "Need help") -> dict:
    r = await client.post(
        "/api/v1/tickets",
        json={"subject": subject, "body": "My account stopped working suddenly."},
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _generate(client: AsyncClient, ticket_id: str) -> dict:
    r = await client.post(f"/api/v1/tickets/{ticket_id}/suggestions", json={})
    assert r.status_code == 201, r.text
    return r.json()


# --------------------------------------------------------------------------- #
# related tickets
# --------------------------------------------------------------------------- #

async def test_related_requester_forbidden(api: ClientFactory) -> None:
    """Requesters get 403 on GET /tickets/{id}/related."""
    owner = await _register(api, org_name="Acme Rel1", email="owner@rel1.test")
    await _add_user(owner, email="req@rel1.test", role="requester")
    requester = await _login(api, email="req@rel1.test")

    ticket = await _create_ticket(owner)
    r = await requester.get(f"/api/v1/tickets/{ticket['id']}/related")
    assert r.status_code == 403


async def test_related_cross_org_404(api: ClientFactory) -> None:
    """Cross-org ticket returns 404 on the related endpoint."""
    owner_a = await _register(api, org_name="Acme RelA", email="owner@rela.test")
    owner_b = await _register(api, org_name="Acme RelB", email="owner@relb.test")

    ticket_a = await _create_ticket(owner_a)
    r = await owner_b.get(f"/api/v1/tickets/{ticket_a['id']}/related")
    assert r.status_code == 404


async def test_related_self_match_excluded(api: ClientFactory) -> None:
    """The source ticket must never appear in its own related list."""
    owner = await _register(api, org_name="Acme SelfRel", email="owner@selfrel.test")
    ticket = await _create_ticket(owner)

    r = await owner.get(f"/api/v1/tickets/{ticket['id']}/related")
    assert r.status_code == 200
    related_ids = [item["ticket_id"] for item in r.json()]
    assert ticket["id"] not in related_ids


async def test_related_returns_list(api: ClientFactory) -> None:
    """GET /tickets/{id}/related returns a list (possibly empty with fake provider)."""
    owner = await _register(api, org_name="Acme RelList", email="owner@rellist.test")
    ticket = await _create_ticket(owner)

    r = await owner.get(f"/api/v1/tickets/{ticket['id']}/related")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


# --------------------------------------------------------------------------- #
# escalation
# --------------------------------------------------------------------------- #

async def test_escalate_creates_row_and_internal_message(api: ClientFactory) -> None:
    """POST /tickets/{id}/escalate creates escalation row, internal message, status=escalated."""
    owner = await _register(api, org_name="Acme Esc1", email="owner@esc1.test")
    ticket = await _create_ticket(owner)

    r = await owner.post(
        f"/api/v1/tickets/{ticket['id']}/escalate",
        json={"reason": "low_confidence", "note": "Confidence below threshold."},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert "escalation" in body
    assert body["escalation"]["reason"] == "low_confidence"
    assert body["escalation"]["ticket_id"] == ticket["id"]
    assert "summary" in body
    assert isinstance(body["summary"], str)
    assert len(body["summary"]) > 0

    # Ticket status must be escalated now.
    detail = (await owner.get(f"/api/v1/tickets/{ticket['id']}")).json()
    assert detail["status"] == "escalated"

    # Internal message must exist.
    internal_messages = [m for m in detail["messages"] if m["is_internal"]]
    assert len(internal_messages) >= 1


async def test_escalate_summary_not_visible_to_requester(api: ClientFactory) -> None:
    """The handoff summary is an internal message -- requesters must not see it.

    The ticket is created by the requester (so they own it and can view it).
    The owner then escalates it. The requester must not see the internal summary.
    """
    owner = await _register(api, org_name="Acme Esc2", email="owner@esc2.test")
    req_data = await _add_user(owner, email="req@esc2.test", role="requester")
    requester = await _login(api, email="req@esc2.test")

    # Requester creates the ticket (so their requester_id is set, allowing them to view it).
    ticket = await _create_ticket(requester)

    r = await owner.post(
        f"/api/v1/tickets/{ticket['id']}/escalate",
        json={"reason": "policy_risk"},
    )
    assert r.status_code == 201, r.text

    # Requester views their ticket -- must succeed (200), not 404.
    req_resp = await requester.get(f"/api/v1/tickets/{ticket['id']}")
    assert req_resp.status_code == 200, req_resp.text
    req_detail = req_resp.json()

    # Requester must not see any internal messages.
    for msg in req_detail.get("messages", []):
        assert not msg["is_internal"], f"Requester saw internal message: {msg['body']}"


async def test_escalate_requester_forbidden(api: ClientFactory) -> None:
    """Requesters get 403 on the escalate endpoint."""
    owner = await _register(api, org_name="Acme EscReq", email="owner@escreq.test")
    await _add_user(owner, email="req@escreq.test", role="requester")
    requester = await _login(api, email="req@escreq.test")

    ticket = await _create_ticket(owner)
    r = await requester.post(
        f"/api/v1/tickets/{ticket['id']}/escalate",
        json={"reason": "other"},
    )
    assert r.status_code == 403


async def test_escalate_cross_org_404(api: ClientFactory) -> None:
    """Escalating another org's ticket returns 404."""
    owner_a = await _register(api, org_name="Acme EscA", email="owner@esca.test")
    owner_b = await _register(api, org_name="Acme EscB", email="owner@escb.test")

    ticket_a = await _create_ticket(owner_a)
    r = await owner_b.post(
        f"/api/v1/tickets/{ticket_a['id']}/escalate",
        json={"reason": "other"},
    )
    assert r.status_code == 404


# --------------------------------------------------------------------------- #
# feedback capture
# --------------------------------------------------------------------------- #

async def test_feedback_written_on_reject(api: ClientFactory) -> None:
    """Rejecting a suggestion writes a feedback row visible in GET /tickets/{id}."""
    owner = await _register(api, org_name="Acme FbReject", email="owner@fbreject.test")
    ticket = await _create_ticket(owner)
    suggestion = await _generate(owner, ticket["id"])

    r = await owner.post(
        f"/api/v1/suggestions/{suggestion['id']}/reject",
        json={"reason_code": "inaccurate", "comment": "Numbers are wrong."},
    )
    assert r.status_code == 200, r.text

    detail = (await owner.get(f"/api/v1/tickets/{ticket['id']}")).json()
    feedback = detail.get("feedback", [])
    assert len(feedback) >= 1
    fb = feedback[0]
    assert fb["action"] == "reject"
    assert fb["reason_code"] == "inaccurate"
    assert fb["suggestion_id"] == suggestion["id"]


async def test_feedback_written_on_accept_with_edit(api: ClientFactory) -> None:
    """Accepting with an edit writes a feedback row with action='edit'."""
    owner = await _register(api, org_name="Acme FbEdit", email="owner@fbedit.test")
    ticket = await _create_ticket(owner)
    suggestion = await _generate(owner, ticket["id"])

    edit_text = "Here is my corrected answer."
    r = await owner.post(
        f"/api/v1/suggestions/{suggestion['id']}/accept",
        json={"answer": edit_text},
    )
    assert r.status_code == 200, r.text

    detail = (await owner.get(f"/api/v1/tickets/{ticket['id']}")).json()
    feedback = detail.get("feedback", [])
    assert len(feedback) >= 1
    actions = [fb["action"] for fb in feedback]
    assert "edit" in actions


async def test_feedback_not_visible_to_requester(api: ClientFactory) -> None:
    """Feedback rows must not appear in a requester's ticket detail."""
    owner = await _register(api, org_name="Acme FbReq", email="owner@fbreq.test")
    await _add_user(owner, email="req@fbreq.test", role="requester")
    requester = await _login(api, email="req@fbreq.test")

    ticket = await _create_ticket(owner)
    suggestion = await _generate(owner, ticket["id"])
    await owner.post(
        f"/api/v1/suggestions/{suggestion['id']}/reject",
        json={"reason_code": "other"},
    )

    req_detail = (await requester.get(f"/api/v1/tickets/{ticket['id']}")).json()
    # Requesters get an empty feedback list.
    assert req_detail.get("feedback", []) == []


async def test_new_reject_codes_accepted(api: ClientFactory) -> None:
    """Week 5 reason codes (wrong_team, missing_context, policy_risk) are accepted."""
    owner = await _register(api, org_name="Acme NewCode", email="owner@newcode.test")
    ticket = await _create_ticket(owner)

    for code in ["wrong_team", "missing_context", "policy_risk"]:
        sugg = await _generate(owner, ticket["id"])
        r = await owner.post(
            f"/api/v1/suggestions/{sugg['id']}/reject",
            json={"reason_code": code},
        )
        assert r.status_code == 200, f"code={code}: {r.text}"


# --------------------------------------------------------------------------- #
# cost analytics
# --------------------------------------------------------------------------- #

async def test_cost_analytics_owner_200(api: ClientFactory) -> None:
    """GET /analytics/costs returns 200 for an owner."""
    owner = await _register(api, org_name="Acme Cost1", email="owner@cost1.test")
    r = await owner.get("/api/v1/analytics/costs")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "total_cost_usd" in body
    assert "by_purpose" in body
    # Frontend contract: these exact keys are read by cost-analytics.tsx.
    assert "total_calls" in body
    assert "tickets_with_calls" in body
    assert all("label" in item for item in body["by_purpose"])
    assert "by_model" in body
    assert "window" in body


async def test_cost_analytics_requester_403(api: ClientFactory) -> None:
    """Requesters get 403 on GET /analytics/costs."""
    owner = await _register(api, org_name="Acme Cost2", email="owner@cost2.test")
    await _add_user(owner, email="req@cost2.test", role="requester")
    requester = await _login(api, email="req@cost2.test")

    r = await requester.get("/api/v1/analytics/costs")
    assert r.status_code == 403


async def test_cost_analytics_null_cost_per_ticket_when_no_calls(api: ClientFactory) -> None:
    """cost_per_ticket is null when no model_calls exist for the org."""
    owner = await _register(api, org_name="Acme CostNull", email="owner@costnull.test")
    r = await owner.get("/api/v1/analytics/costs")
    assert r.status_code == 200
    body = r.json()
    # A fresh org with no model calls should have null cost_per_ticket.
    assert body["cost_per_ticket"] is None


async def test_cost_analytics_org_isolation(api: ClientFactory) -> None:
    """Cost analytics for org A must not include calls from org B."""
    owner_a = await _register(api, org_name="Acme CostA", email="owner@costa.test")
    owner_b = await _register(api, org_name="Acme CostB", email="owner@costb.test")

    # Generate a suggestion for org A (creates model_call rows).
    ticket_a = await _create_ticket(owner_a)
    await _generate(owner_a, ticket_a["id"])

    # Org B should see zero cost from org A's calls.
    r = await owner_b.get("/api/v1/analytics/costs")
    assert r.status_code == 200
    body = r.json()
    # Org B has no calls so cost_per_ticket is null and total is 0.
    assert body["cost_per_ticket"] is None
    assert float(body["total_cost_usd"]) == 0.0


# --------------------------------------------------------------------------- #
# model_calls ledger gap closure
# --------------------------------------------------------------------------- #

async def test_routing_creates_model_call_row(api: ClientFactory) -> None:
    """POST /tickets/{id}/route inserts a model_call row with purpose=routing."""
    from sqlalchemy import select, text

    owner = await _register(api, org_name="Acme MCRoute", email="owner@mcroute.test")
    ticket = await _create_ticket(owner)

    r = await owner.post(f"/api/v1/tickets/{ticket['id']}/route")
    assert r.status_code == 200, r.text

    # Check via analytics that routing calls appear.
    r2 = await owner.get("/api/v1/analytics/costs")
    body = r2.json()
    purposes = [item["label"] for item in body["by_purpose"]]
    assert "routing" in purposes


async def test_suggestion_creates_embedding_model_call_row(api: ClientFactory) -> None:
    """POST /tickets/{id}/suggestions inserts model_call rows including embedding."""
    owner = await _register(api, org_name="Acme MCEmbed", email="owner@mcembed.test")
    ticket = await _create_ticket(owner)

    await _generate(owner, ticket["id"])

    r = await owner.get("/api/v1/analytics/costs")
    body = r.json()
    purposes = [item["label"] for item in body["by_purpose"]]
    # embedding is recorded via retrieval.search when ticket_id is provided.
    assert "embedding" in purposes
