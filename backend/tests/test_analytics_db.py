"""Integration tests for GET /analytics/routing and needs_review ticket filter.

Gated: set RUN_DB_TESTS=1 to run. Uses the same rolled-back transaction
fixture pattern as test_api_db.py so nothing persists after the test.

Coverage:
- owner 200, requester 403, cross-org isolation
- needs_review filter on GET /tickets
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Awaitable, Callable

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

    from contextlib import AsyncExitStack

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
# helpers (duplicated from test_api_db.py to keep tests self-contained)
# --------------------------------------------------------------------------- #
async def register(
    api: ClientFactory,
    *,
    org_name: str,
    email: str,
    name: str = "Owner",
) -> AsyncClient:
    client = await api()
    r = await client.post(
        "/api/v1/auth/register",
        json={"org_name": org_name, "email": email, "password": PASSWORD, "name": name},
    )
    assert r.status_code == 201, r.text
    return client


async def login(
    api: ClientFactory,
    *,
    email: str,
    password: str = PASSWORD,
    org_slug: str | None = None,
) -> AsyncClient:
    client = await api()
    body: dict[str, str] = {"email": email, "password": password}
    if org_slug is not None:
        body["org_slug"] = org_slug
    r = await client.post("/api/v1/auth/login", json=body)
    assert r.status_code == 200, r.text
    return client


async def add_user(
    owner: AsyncClient,
    *,
    email: str,
    role: str,
    name: str = "Teammate",
) -> dict[str, object]:
    r = await owner.post(
        "/api/v1/admin/users",
        json={"email": email, "password": PASSWORD, "name": name, "role": role},
    )
    assert r.status_code == 201, r.text
    return r.json()


async def create_ticket(
    client: AsyncClient,
    *,
    subject: str = "Charged twice",
) -> dict[str, object]:
    r = await client.post(
        "/api/v1/tickets",
        json={"subject": subject, "body": "I see two charges on my invoice, please refund"},
    )
    assert r.status_code == 201, r.text
    return r.json()


# --------------------------------------------------------------------------- #
# analytics auth
# --------------------------------------------------------------------------- #
async def test_analytics_routing_owner_200(api: ClientFactory) -> None:
    owner = await register(api, org_name="Analytics Org", email="owner@analytics.test")
    r = await owner.get("/api/v1/analytics/routing")
    assert r.status_code == 200, r.text
    data = r.json()
    # Schema check
    assert "total" in data
    assert "bands" in data
    assert "low_confidence_rate" in data
    assert "avg_confidence" in data
    assert "p95_latency_ms" in data
    assert "total_cost_usd" in data
    assert "cost_per_1k" in data
    assert "by_team" in data
    assert "window" in data
    # Fresh org: no routing decisions yet
    assert data["total"] == 0


async def test_analytics_routing_agent_200(api: ClientFactory) -> None:
    owner = await register(api, org_name="Agent Analytics", email="owner@agentana.test")
    await add_user(owner, email="agent@agentana.test", role="agent")
    agent = await login(api, email="agent@agentana.test")
    r = await agent.get("/api/v1/analytics/routing")
    assert r.status_code == 200, r.text


async def test_analytics_routing_requester_403(api: ClientFactory) -> None:
    owner = await register(api, org_name="Requester Analytics", email="owner@reqana.test")
    await add_user(owner, email="user@reqana.test", role="requester")
    requester = await login(api, email="user@reqana.test")
    r = await requester.get("/api/v1/analytics/routing")
    assert r.status_code == 403, r.text


async def test_analytics_routing_unauthenticated_401(api: ClientFactory) -> None:
    anon = await api()
    r = await anon.get("/api/v1/analytics/routing")
    assert r.status_code == 401


async def test_analytics_routing_cross_org_isolation(api: ClientFactory) -> None:
    """Owner A's analytics must not see org B's routing decisions."""
    owner_a = await register(api, org_name="Routing Org A", email="owner@roa.test")
    await add_user(owner_a, email="agent@roa.test", role="agent")
    await add_user(owner_a, email="user@roa.test", role="requester")
    agent_a = await login(api, email="agent@roa.test")
    requester_a = await login(api, email="user@roa.test")

    owner_b = await register(api, org_name="Routing Org B", email="owner@rob.test")
    await add_user(owner_b, email="agent@rob.test", role="agent")
    await add_user(owner_b, email="user@rob.test", role="requester")
    agent_b = await login(api, email="agent@rob.test")
    requester_b = await login(api, email="user@rob.test")

    # Create and route a ticket in org B
    ticket_b = await create_ticket(requester_b, subject="Org B billing issue")
    route_r = await agent_b.post(f"/api/v1/tickets/{ticket_b['id']}/route")
    assert route_r.status_code == 200, route_r.text

    # Org B's analytics should see 1 decision
    r_b = await owner_b.get("/api/v1/analytics/routing")
    assert r_b.json()["total"] == 1

    # Org A's analytics must see 0 decisions (isolation)
    r_a = await owner_a.get("/api/v1/analytics/routing")
    assert r_a.json()["total"] == 0, (
        f"Cross-org leak: org A analytics shows {r_a.json()['total']} decisions "
        f"(should be 0); org B had 1"
    )


async def test_analytics_routing_after_route(api: ClientFactory) -> None:
    """After routing a ticket, analytics totals and band counts update."""
    owner = await register(api, org_name="Route Analytics Co", email="owner@routeana.test")
    await add_user(owner, email="user@routeana.test", role="requester")
    await add_user(owner, email="agent@routeana.test", role="agent")
    requester = await login(api, email="user@routeana.test")
    agent = await login(api, email="agent@routeana.test")

    ticket = await create_ticket(requester, subject="Invoice double charge")
    r = await agent.post(f"/api/v1/tickets/{ticket['id']}/route")
    assert r.status_code == 200, r.text

    # Route result includes the new fields
    result = r.json()
    assert "decision" in result
    assert result["decision"] in ("auto", "review", "human")
    assert "margin" in result
    assert isinstance(result["margin"], float)
    assert "probabilities" in result

    # Analytics now shows 1 total
    ana = (await owner.get("/api/v1/analytics/routing")).json()
    assert ana["total"] == 1
    total_bands = ana["bands"]["auto"] + ana["bands"]["review"] + ana["bands"]["human"]
    assert total_bands == 1

    # time-window filter: very old 'from' returns everything
    import datetime

    old_from = "2000-01-01T00:00:00"
    ana_filtered = (
        await owner.get("/api/v1/analytics/routing", params={"from": old_from})
    ).json()
    assert ana_filtered["total"] == 1

    # time-window: future 'from' returns nothing
    future_from = "2099-01-01T00:00:00"
    ana_empty = (
        await owner.get("/api/v1/analytics/routing", params={"from": future_from})
    ).json()
    assert ana_empty["total"] == 0


# --------------------------------------------------------------------------- #
# GET /analytics/summary
# --------------------------------------------------------------------------- #
async def test_analytics_summary_empty_org_nulls(api: ClientFactory) -> None:
    owner = await register(api, org_name="Summary Empty", email="owner@sumempty.test")
    r = await owner.get("/api/v1/analytics/summary")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total_tickets"] == 0
    assert data["ai_tickets"] == 0
    # Empty denominators must be null, never 0.
    assert data["deflection_rate"] is None
    assert data["containment_rate"] is None
    assert data["human_touch_rate"] is None
    assert data["time_to_first_response"] is None
    # No CSAT / reopen model yet.
    assert data["csat"] is None
    assert data["reopen_rate"] is None


async def test_analytics_summary_requester_403(api: ClientFactory) -> None:
    owner = await register(api, org_name="Summary Req", email="owner@sumreq.test")
    await add_user(owner, email="user@sumreq.test", role="requester")
    requester = await login(api, email="user@sumreq.test")
    r = await requester.get("/api/v1/analytics/summary")
    assert r.status_code == 403, r.text


async def test_analytics_summary_first_response_after_agent_reply(api: ClientFactory) -> None:
    owner = await register(api, org_name="Summary FRT", email="owner@sumfrt.test")
    await add_user(owner, email="user@sumfrt.test", role="requester")
    await add_user(owner, email="agent@sumfrt.test", role="agent")
    requester = await login(api, email="user@sumfrt.test")
    agent = await login(api, email="agent@sumfrt.test")

    ticket = await create_ticket(requester, subject="Where is my invoice")
    # A requester's own message must not count as a first response.
    await requester.post(
        f"/api/v1/tickets/{ticket['id']}/messages", json={"body": "Any update?"}
    )
    reply = await agent.post(
        f"/api/v1/tickets/{ticket['id']}/messages", json={"body": "On it.", "is_internal": False}
    )
    assert reply.status_code == 201, reply.text

    data = (await owner.get("/api/v1/analytics/summary")).json()
    assert data["total_tickets"] == 1
    assert data["time_to_first_response"] is not None
    assert data["time_to_first_response"] >= 0


# --------------------------------------------------------------------------- #
# needs_review filter
# --------------------------------------------------------------------------- #
async def test_needs_review_filter_on_tickets(api: ClientFactory) -> None:
    """GET /tickets?needs_review=true should only return routed-to-review/human tickets."""
    owner = await register(api, org_name="Review Filter Co", email="owner@revfil.test")
    await add_user(owner, email="user@revfil.test", role="requester")
    await add_user(owner, email="agent@revfil.test", role="agent")
    requester = await login(api, email="user@revfil.test")
    agent = await login(api, email="agent@revfil.test")

    # Create two tickets and route them (fake provider will assign bands)
    ticket1 = await create_ticket(requester, subject="Invoice double charge")
    ticket2 = await create_ticket(requester, subject="Login issue")

    for t in (ticket1, ticket2):
        r = await agent.post(f"/api/v1/tickets/{t['id']}/route")
        assert r.status_code == 200, r.text

    # needs_review filter: returns either 0, 1, or 2 tickets depending on bands assigned
    # (fake provider will typically assign review or auto — just check no server error)
    needs_review_resp = await agent.get("/api/v1/tickets", params={"needs_review": "true"})
    assert needs_review_resp.status_code == 200
    review_tickets = needs_review_resp.json()
    assert isinstance(review_tickets, list)

    no_review_resp = await agent.get("/api/v1/tickets", params={"needs_review": "false"})
    assert no_review_resp.status_code == 200

    # Non-routed ticket should NOT appear in needs_review results
    # (it has no routing decision so the correlated subquery returns NULL)
    unrouted = await create_ticket(requester, subject="Unrouted ticket")
    nr = await agent.get("/api/v1/tickets", params={"needs_review": "true"})
    unrouted_ids = {t["id"] for t in nr.json()}
    assert unrouted["id"] not in unrouted_ids, (
        "Unrouted ticket should not appear in needs_review=true filter"
    )


async def test_needs_review_requires_no_routing_decisions_for_new_ticket(
    api: ClientFactory,
) -> None:
    """New ticket with no routing decision should not appear in needs_review=true."""
    owner = await register(api, org_name="New Ticket Filter", email="owner@ntf.test")
    await add_user(owner, email="user@ntf.test", role="requester")
    await add_user(owner, email="agent@ntf.test", role="agent")
    requester = await login(api, email="user@ntf.test")
    agent = await login(api, email="agent@ntf.test")

    ticket = await create_ticket(requester, subject="Brand new ticket")
    nr = await agent.get("/api/v1/tickets", params={"needs_review": "true"})
    assert ticket["id"] not in {t["id"] for t in nr.json()}

    nf = await agent.get("/api/v1/tickets", params={"needs_review": "false"})
    assert ticket["id"] not in {t["id"] for t in nf.json()}
