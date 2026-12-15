"""HTTP + Postgres integration tests for Week 1 (auth, RBAC, tickets, teams).

Gated: set `RUN_DB_TESTS=1` to run. They use the real database configured in
`.env` (`TEST_DATABASE_URL`, else `DATABASE_URL`) inside an outer transaction
that is **always rolled back** — no truncate, no drop, nothing survives a run.

The session handed to FastAPI joins the outer transaction with
`join_transaction_mode="create_savepoint"`, so the app's per-request
`commit()` releases a savepoint while the outer rollback still discards
everything.

    $env:RUN_DB_TESTS = "1"
    .\\.venv\\Scripts\\python.exe -m pytest tests/test_api_db.py -q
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
async def register(
    api: ClientFactory,
    *,
    org_name: str,
    email: str,
    name: str = "Owner",
) -> AsyncClient:
    client = await api()
    response = await client.post(
        "/api/v1/auth/register",
        json={"org_name": org_name, "email": email, "password": PASSWORD, "name": name},
    )
    assert response.status_code == 201, response.text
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
    response = await client.post("/api/v1/auth/login", json=body)
    assert response.status_code == 200, response.text
    return client


async def add_user(
    owner: AsyncClient,
    *,
    email: str,
    role: str,
    name: str = "Teammate",
) -> dict[str, object]:
    response = await owner.post(
        "/api/v1/admin/users",
        json={"email": email, "password": PASSWORD, "name": name, "role": role},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def create_ticket(
    client: AsyncClient, *, subject: str = "Charged twice"
) -> dict[str, object]:
    response = await client.post(
        "/api/v1/tickets",
        json={"subject": subject, "body": "I see two charges on my invoice, please refund"},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def team_id(client: AsyncClient, name: str) -> str:
    response = await client.get("/api/v1/teams")
    assert response.status_code == 200, response.text
    for team in response.json():
        if team["name"] == name:
            return str(team["id"])
    raise AssertionError(f"team {name!r} not found")


# --------------------------------------------------------------------------- #
# auth
# --------------------------------------------------------------------------- #
async def test_register_login_me_logout(api: ClientFactory) -> None:
    owner = await register(api, org_name="Acme Support", email="owner@acme.test", name="Ada")

    me = await owner.get("/api/v1/me")
    assert me.status_code == 200
    body = me.json()
    assert body["user"]["role"] == "owner"
    assert body["user"]["email"] == "owner@acme.test"
    assert body["org"]["slug"] == "acme-support"

    # The org gets the PLAN §5.1 taxonomy on registration.
    teams = await owner.get("/api/v1/teams")
    assert teams.status_code == 200
    assert {"billing", "technical", "other"} <= {team["name"] for team in teams.json()}

    assert (await owner.post("/api/v1/auth/logout")).status_code == 204
    assert (await owner.get("/api/v1/me")).status_code == 401

    bad = await (await api()).post(
        "/api/v1/auth/login", json={"email": "owner@acme.test", "password": "wrong-password"}
    )
    assert bad.status_code == 401

    back = await login(api, email="owner@acme.test")
    assert (await back.get("/api/v1/me")).status_code == 200


async def test_login_needs_org_slug_when_email_exists_twice(api: ClientFactory) -> None:
    await register(api, org_name="Acme One", email="shared@acme.test")
    await register(api, org_name="Acme Two", email="shared@acme.test")

    anon = await api()
    ambiguous = await anon.post(
        "/api/v1/auth/login", json={"email": "shared@acme.test", "password": PASSWORD}
    )
    assert ambiguous.status_code == 400
    assert "org_slug" in ambiguous.json()["detail"]

    scoped = await login(api, email="shared@acme.test", org_slug="acme-two")
    me = await scoped.get("/api/v1/me")
    assert me.status_code == 200
    assert me.json()["org"]["slug"] == "acme-two"


async def test_session_payload_carries_capabilities_and_scope(api: ClientFactory) -> None:
    """`/me` is the UI's only channel for grants, so it must be resolved server-side."""
    owner = await register(api, org_name="Acme Access", email="owner@access.test")
    owner_payload = (await owner.get("/api/v1/me")).json()
    assert "admin:org" in owner_payload["capabilities"]
    assert "ticket:view" in owner_payload["capabilities"]
    assert owner_payload["scope"]["all_departments"] is True
    assert owner_payload["scope"]["knowledge_mode"] == "all"

    await add_user(owner, email="req@access.test", role="requester")
    requester = await login(api, email="req@access.test")
    requester_payload = (await requester.get("/api/v1/me")).json()
    capabilities = set(requester_payload["capabilities"])
    assert "ticket:view_own" in capabilities
    assert "ticket:view" not in capabilities
    assert "admin:org" not in capabilities
    assert requester_payload["scope"]["all_departments"] is False
    assert requester_payload["scope"]["knowledge_mode"] == "departments"


async def test_login_response_carries_the_same_session_payload(api: ClientFactory) -> None:
    await register(api, org_name="Acme Login", email="owner@login.test")
    anonymous = await api()
    response = await anonymous.post(
        "/api/v1/auth/login", json={"email": "owner@login.test", "password": PASSWORD}
    )
    assert response.status_code == 200
    body = response.json()
    assert "admin:org" in body["capabilities"]
    assert body["scope"]["knowledge_mode"] == "all"


async def test_unauthenticated_requests_are_rejected(api: ClientFactory) -> None:
    anon = await api()
    for method, path in (
        ("GET", "/api/v1/me"),
        ("GET", "/api/v1/tickets"),
        ("GET", "/api/v1/teams"),
        ("GET", "/api/v1/admin/teams"),
        ("POST", "/api/v1/route/preview"),
        ("POST", "/api/v1/kb/documents"),
        ("POST", "/api/v1/kb/search"),
    ):
        response = await anon.request(
            method, path, json={"subject": "x", "body": "y"} if method == "POST" else None
        )
        assert response.status_code == 401, f"{method} {path} -> {response.status_code}"


# --------------------------------------------------------------------------- #
# cross-org isolation
# --------------------------------------------------------------------------- #
async def test_two_orgs_are_fully_isolated(api: ClientFactory) -> None:
    owner_a = await register(api, org_name="Org Alpha", email="owner@alpha.test")
    await add_user(owner_a, email="agent@alpha.test", role="agent")
    await add_user(owner_a, email="user@alpha.test", role="requester")
    agent_a = await login(api, email="agent@alpha.test")
    requester_a = await login(api, email="user@alpha.test")

    owner_b = await register(api, org_name="Org Beta", email="owner@beta.test")
    await add_user(owner_b, email="user@beta.test", role="requester")
    await add_user(owner_b, email="agent@beta.test", role="agent")
    requester_b = await login(api, email="user@beta.test")
    agent_b = await login(api, email="agent@beta.test")

    foreign_ticket = await create_ticket(requester_b, subject="Beta-only ticket")
    foreign_id = foreign_ticket["id"]

    # Same-org readers can see it.
    assert (await requester_b.get(f"/api/v1/tickets/{foreign_id}")).status_code == 200
    assert (await agent_b.get(f"/api/v1/tickets/{foreign_id}")).status_code == 200

    # Every role in the other org gets a 404 — never a 403 (no existence leak).
    for outsider in (owner_a, agent_a, requester_a):
        assert (await outsider.get(f"/api/v1/tickets/{foreign_id}")).status_code == 404

    # Lists never cross tenants.
    for outsider in (owner_a, agent_a):
        listed = await outsider.get("/api/v1/tickets")
        assert listed.status_code == 200
        assert foreign_id not in {ticket["id"] for ticket in listed.json()}

    # Writes cannot cross tenants either.
    assert (
        await agent_a.post(
            f"/api/v1/tickets/{foreign_id}/messages", json={"body": "hijack attempt"}
        )
    ).status_code == 404
    assert (
        await agent_a.patch(f"/api/v1/tickets/{foreign_id}", json={"status": "open"})
    ).status_code == 404

    # Teams are per-org: alpha cannot assign a beta team.
    beta_team = await team_id(owner_b, "billing")
    local_ticket = await create_ticket(agent_a, subject="Alpha ticket")
    rejected = await agent_a.patch(
        f"/api/v1/tickets/{local_ticket['id']}", json={"team_id": beta_team}
    )
    assert rejected.status_code == 422

    # The KB placeholder store is partitioned by org, like every other read.
    ingested = await agent_a.post(
        "/api/v1/kb/documents",
        json={"title": "Alpha runbook", "content": "# Refunds\n\nAlpha-only watermark"},
    )
    assert ingested.status_code == 200, ingested.text
    alpha_hits = await agent_a.post(
        "/api/v1/kb/search", json={"query": "Alpha-only watermark"}
    )
    assert alpha_hits.status_code == 200 and alpha_hits.json()
    beta_hits = await agent_b.post("/api/v1/kb/search", json={"query": "Alpha-only watermark"})
    assert beta_hits.status_code == 200 and beta_hits.json() == []


# --------------------------------------------------------------------------- #
# requester scoping
# --------------------------------------------------------------------------- #
async def test_requester_sees_only_own_tickets(api: ClientFactory) -> None:
    owner = await register(api, org_name="Solo Co", email="owner@solo.test")
    await add_user(owner, email="first@solo.test", role="requester")
    await add_user(owner, email="second@solo.test", role="requester")
    first = await login(api, email="first@solo.test")
    second = await login(api, email="second@solo.test")

    ticket = await create_ticket(first, subject="Mine only")
    assert (await first.get(f"/api/v1/tickets/{ticket['id']}")).status_code == 200

    assert (await second.get(f"/api/v1/tickets/{ticket['id']}")).status_code == 404
    listed = await second.get("/api/v1/tickets")
    assert listed.json() == []

    # An agent sees both requesters' tickets for the org.
    await add_user(owner, email="agent@solo.test", role="agent")
    agent = await login(api, email="agent@solo.test")
    assert ticket["id"] in {t["id"] for t in (await agent.get("/api/v1/tickets")).json()}


# --------------------------------------------------------------------------- #
# ticket lifecycle
# --------------------------------------------------------------------------- #
async def test_ticket_create_list_patch_rbac(api: ClientFactory) -> None:
    owner = await register(api, org_name="Lifecycle Ltd", email="owner@lifecycle.test")
    created_user = await add_user(owner, email="user@lifecycle.test", role="requester")
    await add_user(owner, email="agent@lifecycle.test", role="agent")
    requester = await login(api, email="user@lifecycle.test")
    agent = await login(api, email="agent@lifecycle.test")

    ticket = await create_ticket(requester)
    assert ticket["status"] == "new"
    assert ticket["requester_id"] == created_user["id"]
    assert ticket["team"] is None
    ticket_id = ticket["id"]

    # Requesters cannot triage.
    assert (
        await requester.patch(f"/api/v1/tickets/{ticket_id}", json={"status": "open"})
    ).status_code == 403
    assert (
        await requester.patch(f"/api/v1/tickets/{ticket_id}", json={"priority": "urgent"})
    ).status_code == 403

    # …but they may close their own ticket.
    closed = await requester.patch(f"/api/v1/tickets/{ticket_id}", json={"status": "closed"})
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "closed"
    assert closed.json()["resolved_at"] is not None

    # Agents can triage everything.
    billing = await team_id(agent, "billing")
    triaged = await agent.patch(
        f"/api/v1/tickets/{ticket_id}",
        json={
            "status": "open",
            "priority": "high",
            "team_id": billing,
            "assignee_id": created_user["id"],
        },
    )
    assert triaged.status_code == 200, triaged.text
    body = triaged.json()
    assert body["status"] == "open"
    assert body["priority"] == "high"
    assert body["team"] == "billing"
    assert body["team_id"] == billing
    assert body["assignee_id"] == created_user["id"]
    assert body["resolved_at"] is None

    # Filters.
    assert len((await agent.get("/api/v1/tickets", params={"status": "open"})).json()) == 1
    assert len((await agent.get("/api/v1/tickets", params={"status": "closed"})).json()) == 0
    assert len((await agent.get("/api/v1/tickets", params={"team_id": billing})).json()) == 1
    assert (
        len((await agent.get("/api/v1/tickets", params={"assignee_id": created_user["id"]})).json())
        == 1
    )


# --------------------------------------------------------------------------- #
# messages
# --------------------------------------------------------------------------- #
async def test_internal_notes_are_visibility_filtered(api: ClientFactory) -> None:
    owner = await register(api, org_name="Notes Inc", email="owner@notes.test")
    await add_user(owner, email="user@notes.test", role="requester")
    await add_user(owner, email="agent@notes.test", role="agent")
    requester = await login(api, email="user@notes.test")
    agent = await login(api, email="agent@notes.test")

    ticket = await create_ticket(requester)
    ticket_id = ticket["id"]

    public = await requester.post(
        f"/api/v1/tickets/{ticket_id}/messages", json={"body": "Any update?"}
    )
    assert public.status_code == 201, public.text
    assert public.json()["is_internal"] is False

    assert (
        await requester.post(
            f"/api/v1/tickets/{ticket_id}/messages",
            json={"body": "pretend to be staff", "is_internal": True},
        )
    ).status_code == 403

    note = await agent.post(
        f"/api/v1/tickets/{ticket_id}/messages",
        json={"body": "Refund approved internally", "is_internal": True},
    )
    assert note.status_code == 201
    assert note.json()["is_internal"] is True

    reply = await agent.post(
        f"/api/v1/tickets/{ticket_id}/messages", json={"body": "We are on it."}
    )
    assert reply.status_code == 201

    requester_view = await requester.get(f"/api/v1/tickets/{ticket_id}")
    bodies = [message["body"] for message in requester_view.json()["messages"]]
    assert bodies == ["Any update?", "We are on it."]

    agent_view = await agent.get(f"/api/v1/tickets/{ticket_id}")
    assert len(agent_view.json()["messages"]) == 3
    assert agent_view.json()["messages"][1]["is_internal"] is True


# --------------------------------------------------------------------------- #
# teams
# --------------------------------------------------------------------------- #
async def test_team_crud_is_owner_only(api: ClientFactory) -> None:
    owner = await register(api, org_name="Teams Co", email="owner@teams.test")
    await add_user(owner, email="agent@teams.test", role="agent")
    await add_user(owner, email="user@teams.test", role="requester")
    agent = await login(api, email="agent@teams.test")
    requester = await login(api, email="user@teams.test")

    created = await owner.post(
        "/api/v1/admin/teams",
        json={"name": "vip", "description": "Enterprise accounts", "keywords": ["enterprise"]},
    )
    assert created.status_code == 201, created.text
    team_id_value = created.json()["id"]
    assert created.json()["active"] is True

    duplicate = await owner.post("/api/v1/admin/teams", json={"name": "VIP"})
    assert duplicate.status_code == 409

    updated = await owner.patch(
        f"/api/v1/admin/teams/{team_id_value}",
        json={"description": "Enterprise + partner accounts", "active": False},
    )
    assert updated.status_code == 200
    assert updated.json()["active"] is False

    # Agents/requesters: read-only, and inactive teams are hidden from them.
    for role_client in (agent, requester):
        assert (await role_client.get("/api/v1/admin/teams")).status_code == 403
        names = {team["name"] for team in (await role_client.get("/api/v1/teams")).json()}
        assert "vip" not in names
    assert (await agent.post("/api/v1/admin/teams", json={"name": "shadow"})).status_code == 403
    assert (
        await agent.patch(f"/api/v1/admin/teams/{team_id_value}", json={"name": "x"})
    ).status_code == 403
    assert (
        await requester.patch(f"/api/v1/admin/teams/{team_id_value}", json={"name": "x"})
    ).status_code == 403

    # Owner sees it when explicitly asking for inactive teams.
    all_teams = await owner.get("/api/v1/admin/teams", params={"include_inactive": True})
    assert "vip" in {team["name"] for team in all_teams.json()}

    # PATCH on a team from another org is a 404.
    other_owner = await register(api, org_name="Other Teams", email="owner@other.test")
    assert (
        await other_owner.patch(f"/api/v1/admin/teams/{team_id_value}", json={"name": "nope"})
    ).status_code == 404


# --------------------------------------------------------------------------- #
# routing persistence
# --------------------------------------------------------------------------- #
async def test_route_persists_team_and_confidence(api: ClientFactory) -> None:
    owner = await register(api, org_name="Routing Co", email="owner@routing.test")
    await add_user(owner, email="user@routing.test", role="requester")
    await add_user(owner, email="agent@routing.test", role="agent")
    requester = await login(api, email="user@routing.test")
    agent = await login(api, email="agent@routing.test")

    ticket = await create_ticket(requester, subject="Invoice double charge")
    ticket_id = ticket["id"]

    assert (await requester.post(f"/api/v1/tickets/{ticket_id}/route")).status_code == 403

    routed = await agent.post(f"/api/v1/tickets/{ticket_id}/route")
    assert routed.status_code == 200, routed.text
    assert routed.json()["team"] == "billing"

    detail = (await agent.get(f"/api/v1/tickets/{ticket_id}")).json()
    assert detail["team"] == "billing"
    assert detail["team_id"] is not None
    assert detail["confidence"] is not None
    assert detail["routing"]["model"] == "fake-decision"
    assert detail["routing"]["predicted_team"] == "billing"

    # Preview stays unauthenticated-free but authenticated.
    preview = await agent.post(
        "/api/v1/route/preview",
        json={"subject": "Login broken", "body": "cannot log in, password reset fails"},
    )
    assert preview.status_code == 200
    assert preview.json()["team"] == "account"
