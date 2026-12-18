"""Phase 2 (access model, People/Access admin API) HTTP + Postgres tests.

Gated: set ``RUN_DB_TESTS=1`` (use ``scripts/run_db_tests.py`` on Windows).
Every test runs inside a rolled-back outer transaction, so nothing survives.

Pins the Phase 2 exit criteria (plan §11):
- owner preset is immutable; requester is fixed; unknown capabilities rejected;
- last active owner cannot be demoted or deactivated;
- overrides compose with presets and deny wins;
- preview counts match the scoped list queries;
- daily suggestion cap returns 429 at the limit and resets at 00:00 UTC;
- an owner's configuration applies to the agent's very next request;
- every mutation writes one audit row; cross-tenant ids are 404.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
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
ApiPair = tuple[ClientFactory, AsyncSession]


@pytest.fixture
async def api_pair() -> AsyncIterator[ApiPair]:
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
        await reset_scope(session)
        yield session

    app.dependency_overrides[get_db] = _override
    transport = ASGITransport(app=app)

    async with AsyncExitStack() as stack:

        async def make() -> AsyncClient:
            return await stack.enter_async_context(
                AsyncClient(transport=transport, base_url="http://test")
            )

        try:
            yield make, session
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
    api: ClientFactory, *, org_name: str, email: str, name: str = "Owner"
) -> AsyncClient:
    client = await api()
    response = await client.post(
        "/api/v1/auth/register",
        json={"org_name": org_name, "email": email, "password": PASSWORD, "name": name},
    )
    assert response.status_code == 201, response.text
    return client


async def login(
    api: ClientFactory, *, email: str, password: str = PASSWORD
) -> AsyncClient:
    client = await api()
    response = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert response.status_code == 200, response.text
    return client


async def add_user(
    owner: AsyncClient, *, email: str, role: str, name: str = "Teammate"
) -> dict[str, object]:
    response = await owner.post(
        "/api/v1/admin/users",
        json={"email": email, "password": PASSWORD, "name": name, "role": role},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def create_department(owner: AsyncClient, *, name: str) -> dict[str, object]:
    response = await owner.post("/api/v1/admin/departments", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def profile_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "departments": [],
        "all_departments": False,
        "knowledge_mode": "departments",
        "knowledge_department_ids": [],
        "overrides": {},
        "suggestion_accept_threshold": 0.85,
        "max_daily_suggestions": None,
        "notes": "",
    }
    payload.update(overrides)
    return payload


async def put_profile(
    owner: AsyncClient, user_id: str, **overrides: object
) -> dict[str, object]:
    response = await owner.put(
        f"/api/v1/admin/users/{user_id}/profile", json=profile_payload(**overrides)
    )
    assert response.status_code == 200, response.text
    return response.json()


async def ingest(
    client: AsyncClient, *, title: str, department_id: str | None = None
) -> dict[str, object]:
    payload: dict[str, object] = {
        "title": title,
        "content": f"# {title}\n\nContent for {title}.",
    }
    if department_id is not None:
        payload["department_id"] = department_id
    response = await client.post("/api/v1/kb/documents", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# role presets
# --------------------------------------------------------------------------- #
async def test_roles_seeded_owner_immutable_and_reset(api_pair: ApiPair) -> None:
    make, _ = api_pair
    owner = await register(make, org_name="Roles Co", email="owner@roles.test")

    roles = (await owner.get("/api/v1/admin/roles")).json()
    assert {preset["role"] for preset in roles["presets"]} == {
        "owner",
        "agent",
        "requester",
    }
    by_role = {preset["role"]: preset for preset in roles["presets"]}
    assert by_role["owner"]["capabilities"] == roles["defaults"]["owner"]
    assert by_role["agent"]["capabilities"] == roles["defaults"]["agent"]
    assert by_role["requester"]["capabilities"] == roles["defaults"]["requester"]
    assert {item["key"] for item in roles["catalog"]} == set(roles["defaults"]["owner"])
    assert all({"key", "label", "group"} <= set(item) for item in roles["catalog"])

    # Owner cannot be reduced (409); requester is fixed (400).
    reduce_owner = await owner.patch(
        "/api/v1/admin/roles/owner", json={"capabilities": ["ticket:view"]}
    )
    assert reduce_owner.status_code == 409, reduce_owner.text
    patch_requester = await owner.patch(
        "/api/v1/admin/roles/requester",
        json={"capabilities": ["ticket:view"]},
    )
    assert patch_requester.status_code == 400, patch_requester.text

    # Unknown capability and admin:org for non-owner are rejected.
    unknown = await owner.patch(
        "/api/v1/admin/roles/agent",
        json={"capabilities": ["ticket:view", "ticket:delete_all"]},
    )
    assert unknown.status_code == 400, unknown.text
    admin_org = await owner.patch(
        "/api/v1/admin/roles/agent",
        json={"capabilities": ["ticket:view", "admin:org"]},
    )
    assert admin_org.status_code == 400, admin_org.text

    # Unknown role is 404.
    missing = await owner.patch(
        "/api/v1/admin/roles/auditor", json={"capabilities": []}
    )
    assert missing.status_code == 404, missing.text

    # Edit the agent preset, verify persistence and audit row.
    edited = await owner.patch(
        "/api/v1/admin/roles/agent",
        json={"capabilities": ["ticket:view", "kb:read"]},
    )
    assert edited.status_code == 200, edited.text
    after = {p["role"]: p for p in (await owner.get("/api/v1/admin/roles")).json()["presets"]}
    assert after["agent"]["capabilities"] == ["kb:read", "ticket:view"]
    assert after["owner"]["capabilities"] == roles["defaults"]["owner"]

    audit = (
        await owner.get(
            "/api/v1/admin/audit", params={"action": "access.updated", "entity": "role_preset"}
        )
    ).json()["items"]
    assert len(audit) == 1
    assert audit[0]["before"]["role"] == "agent"
    assert audit[0]["after"]["capabilities"] == ["kb:read", "ticket:view"]

    # Reset restores agent/requester defaults and leaves owner intact.
    reset = await owner.post("/api/v1/admin/roles/reset")
    assert reset.status_code == 200, reset.text
    reset_by_role = {p["role"]: p for p in reset.json()["presets"]}
    assert reset_by_role["agent"]["capabilities"] == roles["defaults"]["agent"]
    assert reset_by_role["requester"]["capabilities"] == roles["defaults"]["requester"]
    assert reset_by_role["owner"]["capabilities"] == roles["defaults"]["owner"]


# --------------------------------------------------------------------------- #
# effective access on the very next request (Phase 2 exit criterion)
# --------------------------------------------------------------------------- #
async def test_owner_configuration_applies_on_agents_next_request(
    api_pair: ApiPair,
) -> None:
    make, _ = api_pair
    owner = await register(make, org_name="Live Co", email="owner@live.test")
    alpha = await create_department(owner, name="Alpha")
    agent_row = await add_user(owner, email="agent@live.test", role="agent")
    agent_id = str(agent_row["id"])
    agent = await login(make, email="agent@live.test")

    baseline = (await agent.get("/api/v1/me")).json()
    assert "suggestion:generate" in baseline["capabilities"]
    assert "kb:read_restricted" not in baseline["capabilities"]
    assert "analytics:view" in baseline["capabilities"]
    assert baseline["scope"]["all_departments"] is True

    # Configure the agent: scoped tickets, narrow knowledge, deny one AI
    # capability and grant one restricted-KB capability.
    profile = await put_profile(
        owner,
        agent_id,
        departments=[{"department_id": str(alpha["id"]), "is_lead": True}],
        all_departments=False,
        knowledge_mode="departments",
        knowledge_department_ids=[str(alpha["id"])],
        overrides={
            "suggestion:generate": "deny",
            "kb:read_restricted": "grant",
        },
        suggestion_accept_threshold=0.9,
        max_daily_suggestions=5,
        notes="Night shift",
    )
    assert profile["max_daily_suggestions"] == 5
    assert profile["notes"] == "Night shift"
    assert profile["role_capabilities"]  # inherited list for the Controls tab

    me = (await agent.get("/api/v1/me")).json()
    assert "suggestion:generate" not in me["capabilities"]
    assert "kb:read_restricted" in me["capabilities"]
    assert me["scope"]["all_departments"] is False
    assert me["scope"]["department_ids"] == [str(alpha["id"])]
    assert me["scope"]["lead_department_ids"] == [str(alpha["id"])]
    assert me["scope"]["knowledge_mode"] == "departments"
    assert me["scope"]["knowledge_department_ids"] == [str(alpha["id"])]

    # The deny actually gates the suggestion endpoint on the next request.
    ticket = await owner.post(
        "/api/v1/tickets",
        json={"subject": "Locked out", "body": "Password reset fails."},
    )
    ticket_id = ticket.json()["id"]
    denied = await agent.post(f"/api/v1/tickets/{ticket_id}/suggestions", json={})
    assert denied.status_code == 403, denied.text

    # Preset edit also applies immediately: drop analytics:view.
    patched = await owner.patch(
        "/api/v1/admin/roles/agent",
        json={"capabilities": ["ticket:view", "kb:read"]},
    )
    assert patched.status_code == 200, patched.text
    me = (await agent.get("/api/v1/me")).json()
    assert "analytics:view" not in me["capabilities"]
    assert "kb:read_restricted" in me["capabilities"]  # per-user grant still applies
    assert "kb:ingest" not in me["capabilities"]
    denied_ingest = await agent.post(
        "/api/v1/kb/documents",
        json={"title": "Nope", "content": "# Nope\n\nNot allowed."},
    )
    assert denied_ingest.status_code == 403, denied_ingest.text

    # Role change via PATCH also takes effect on the next request; requester
    # overrides from earlier are ignored because the requester preset is fixed.
    demoted = await owner.patch(
        f"/api/v1/admin/users/{agent_id}",
        json={"role": "requester", "name": "Former Agent"},
    )
    assert demoted.status_code == 200, demoted.text
    assert demoted.json()["role"] == "requester"
    assert demoted.json()["name"] == "Former Agent"
    me = (await agent.get("/api/v1/me")).json()
    assert me["user"]["role"] == "requester"
    assert "kb:read_restricted" not in me["capabilities"]
    assert "ticket:view_own" in me["capabilities"]
    assert me["scope"]["all_departments"] is False
    assert (await agent.get("/api/v1/admin/roles")).status_code == 403


# --------------------------------------------------------------------------- #
# last-owner guard + inactive users
# --------------------------------------------------------------------------- #
async def test_last_owner_guard_and_inactive_login(api_pair: ApiPair) -> None:
    make, _ = api_pair
    owner = await register(make, org_name="Guard Co", email="owner@guard.test")
    me = (await owner.get("/api/v1/me")).json()
    owner_id = me["user"]["id"]

    # Last active owner cannot be demoted or disabled, via PATCH or profile PUT.
    demote = await owner.patch(f"/api/v1/admin/users/{owner_id}", json={"role": "agent"})
    assert demote.status_code == 409, demote.text
    disable = await owner.patch(f"/api/v1/admin/users/{owner_id}", json={"active": False})
    assert disable.status_code == 409, disable.text
    profile_demote = await owner.put(
        f"/api/v1/admin/users/{owner_id}/profile",
        json=profile_payload(role="agent"),
    )
    assert profile_demote.status_code == 409, profile_demote.text
    # Renaming is still allowed.
    renamed = await owner.patch(f"/api/v1/admin/users/{owner_id}", json={"name": "Boss"})
    assert renamed.status_code == 200, renamed.text

    # With a second active owner, demoting the first succeeds.
    second = await add_user(owner, email="second@guard.test", role="owner")
    second_id = str(second["id"])
    second_client = await login(make, email="second@guard.test")
    demoted = await second_client.patch(
        f"/api/v1/admin/users/{owner_id}", json={"role": "agent"}
    )
    assert demoted.status_code == 200, demoted.text

    # The remaining owner is now the last one and cannot be reduced. (The first
    # owner's session lost admin access the moment they were demoted.)
    blocked = await second_client.patch(
        f"/api/v1/admin/users/{second_id}", json={"role": "agent"}
    )
    assert blocked.status_code == 409, blocked.text
    blocked_disable = await second_client.patch(
        f"/api/v1/admin/users/{second_id}", json={"active": False}
    )
    assert blocked_disable.status_code == 409, blocked_disable.text

    # Create an agent, disable them: existing session and fresh login both fail.
    agent_row = await add_user(second_client, email="inactive@guard.test", role="agent")
    agent_id = str(agent_row["id"])
    agent = await login(make, email="inactive@guard.test")
    assert (await agent.get("/api/v1/me")).status_code == 200

    disabled = await second_client.patch(
        f"/api/v1/admin/users/{agent_id}", json={"active": False}
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["active"] is False
    assert (await agent.get("/api/v1/me")).status_code == 401

    fresh = await make()
    bad_login = await fresh.post(
        "/api/v1/auth/login",
        json={"email": "inactive@guard.test", "password": PASSWORD},
    )
    assert bad_login.status_code == 401
    assert bad_login.json()["detail"] == "Invalid email or password"

    # Re-enabling restores login.
    enabled = await second_client.patch(
        f"/api/v1/admin/users/{agent_id}", json={"active": True}
    )
    assert enabled.status_code == 200, enabled.text
    await login(make, email="inactive@guard.test")


# --------------------------------------------------------------------------- #
# merged profile, validation, audit, overrides
# --------------------------------------------------------------------------- #
async def test_profile_roundtrip_validation_and_audit(api_pair: ApiPair) -> None:
    make, _ = api_pair
    owner = await register(make, org_name="Profile Co", email="owner@profile.test")
    alpha = await create_department(owner, name="Alpha")
    beta = await create_department(owner, name="Beta")
    agent_row = await add_user(owner, email="agent@profile.test", role="agent")
    agent_id = str(agent_row["id"])

    saved = await put_profile(
        owner,
        agent_id,
        departments=[{"department_id": str(alpha["id"]), "is_lead": True}],
        all_departments=False,
        knowledge_mode="departments",
        knowledge_department_ids=[str(beta["id"])],
        overrides={"ticket:assign": "deny", "kb:read_restricted": "grant"},
        suggestion_accept_threshold=0.75,
        max_daily_suggestions=3,
        notes="Escalation specialist",
    )
    assert [d["id"] for d in saved["departments"]] == [str(alpha["id"])]
    assert saved["departments"][0]["is_lead"] is True
    assert saved["knowledge_department_ids"] == [str(beta["id"])]
    assert saved["overrides"] == {"kb:read_restricted": "grant", "ticket:assign": "deny"}
    assert saved["suggestion_accept_threshold"] == 0.75
    assert saved["max_daily_suggestions"] == 3

    fetched = (await owner.get(f"/api/v1/admin/users/{agent_id}/profile")).json()
    assert fetched == saved

    # Unknown capability / admin:org override rejected (400).
    for override in ({"made:up": "grant"}, {"admin:org": "grant"}, {"admin:org": "deny"}):
        bad = await owner.put(
            f"/api/v1/admin/users/{agent_id}/profile",
            json=profile_payload(overrides=override),
        )
        assert bad.status_code == 400, bad.text

    # Unknown department rejects the whole write atomically (valid fields too).
    missing_dept = await owner.put(
        f"/api/v1/admin/users/{agent_id}/profile",
        json=profile_payload(
            departments=[{"department_id": "00000000-0000-0000-0000-000000000001"}],
            notes="should not persist",
        ),
    )
    assert missing_dept.status_code == 400, missing_dept.text
    still = (await owner.get(f"/api/v1/admin/users/{agent_id}/profile")).json()
    assert still["notes"] == "Escalation specialist"
    assert [d["id"] for d in still["departments"]] == [str(alpha["id"])]

    # Requesters are fixed: overrides rejected, scope forced off.
    req_row = await add_user(owner, email="req@profile.test", role="requester")
    req_id = str(req_row["id"])
    req_with_override = await owner.put(
        f"/api/v1/admin/users/{req_id}/profile",
        json=profile_payload(overrides={"ticket:view": "grant"}),
    )
    assert req_with_override.status_code == 400, req_with_override.text
    req_profile = await put_profile(
        owner,
        req_id,
        all_departments=True,
        knowledge_mode="all",
        knowledge_department_ids=[str(alpha["id"])],
    )
    assert req_profile["all_departments"] is False
    assert req_profile["knowledge_mode"] == "departments"
    assert req_profile["knowledge_department_ids"] == []
    requester = await login(make, email="req@profile.test")
    me = (await requester.get("/api/v1/me")).json()
    assert set(me["capabilities"]) == {
        "ticket:view_own",
        "ticket:create",
        "ticket:reply",
        "ticket:close",
    }

    # Admin user list carries departments + profile summary.
    listed = (await owner.get("/api/v1/admin/users")).json()["items"]
    by_id = {row["id"]: row for row in listed}
    assert by_id[agent_id]["departments"][0]["name"] == "Alpha"
    assert by_id[agent_id]["profile"]["all_departments"] is False
    assert by_id[agent_id]["profile"]["max_daily_suggestions"] == 3
    assert by_id[req_id]["profile"]["all_departments"] is False
    assert by_id[agent_id]["active"] is True

    # Audit: one access.updated row for the profile save, one user.updated row
    # for the earlier PATCH rename path.
    await owner.patch(f"/api/v1/admin/users/{agent_id}", json={"name": "Renamed"})
    access_rows = (
        await owner.get(
            "/api/v1/admin/audit", params={"action": "access.updated", "entity": "user"}
        )
    ).json()["items"]
    assert len(access_rows) == 1
    assert access_rows[0]["entity_id"] == agent_id
    assert set(access_rows[0]["after"]) >= {"departments", "overrides", "notes"}
    user_rows = (
        await owner.get(
            "/api/v1/admin/audit", params={"action": "user.updated", "entity": "user"}
        )
    ).json()["items"]
    assert [row["entity_id"] for row in user_rows] == [agent_id]
    assert user_rows[0]["before"]["name"] == "Teammate"
    assert user_rows[0]["after"]["name"] == "Renamed"


# --------------------------------------------------------------------------- #
# preview counts + cross-tenant 404
# --------------------------------------------------------------------------- #
async def test_preview_counts_match_scoped_queries(api_pair: ApiPair) -> None:
    make, _ = api_pair
    owner = await register(make, org_name="Preview Co", email="owner@preview.test")
    alpha = await create_department(owner, name="Alpha")
    beta = await create_department(owner, name="Beta")
    agent_row = await add_user(owner, email="agent@preview.test", role="agent")
    agent_id = str(agent_row["id"])
    agent = await login(make, email="agent@preview.test")

    # Route a billing ticket into Alpha, plus an unrouted org-wide ticket.
    teams = (await owner.get("/api/v1/admin/teams")).json()
    billing = next(team for team in teams if team["name"] == "billing")
    patched = await owner.patch(
        f"/api/v1/admin/teams/{billing['id']}", json={"department_id": str(alpha["id"])}
    )
    assert patched.status_code == 200, patched.text
    alpha_ticket = await owner.post(
        "/api/v1/tickets",
        json={"subject": "Charged twice", "body": "Two charges on my invoice"},
    )
    alpha_ticket_id = alpha_ticket.json()["id"]
    routed = await owner.post(f"/api/v1/tickets/{alpha_ticket_id}/route")
    assert routed.status_code == 200, routed.text
    await owner.post(
        "/api/v1/tickets",
        json={"subject": "Export data", "body": "How do I export my data?"},
    )

    await ingest(owner, title="Alpha runbook", department_id=str(alpha["id"]))
    await ingest(owner, title="Beta runbook", department_id=str(beta["id"]))
    await ingest(owner, title="Orgwide handbook")

    # Agent: ticket scope Alpha (membership), knowledge scope Beta.
    await put_profile(
        owner,
        agent_id,
        departments=[{"department_id": str(alpha["id"]), "is_lead": False}],
        all_departments=False,
        knowledge_mode="departments",
        knowledge_department_ids=[str(beta["id"])],
        overrides={"kb:read_restricted": "grant", "ticket:assign": "deny"},
    )

    preview = (await owner.get(f"/api/v1/admin/users/{agent_id}/preview")).json()
    agent_tickets = (await agent.get("/api/v1/tickets")).json()
    agent_docs = (await agent.get("/api/v1/kb/documents")).json()
    me = (await agent.get("/api/v1/me")).json()

    assert preview["tickets_visible"] == len(agent_tickets) == 2
    assert preview["documents_visible"] == len(agent_docs) == 2
    assert preview["capabilities"] == sorted(me["capabilities"])
    assert "kb:read_restricted" in preview["capabilities"]
    assert "ticket:assign" not in preview["capabilities"]

    # Cross-tenant ids are 404, never 403.
    other_owner = await register(make, org_name="Other Co", email="owner@other.test")
    for method, path, body in (
        ("PATCH", f"/api/v1/admin/users/{agent_id}", {"name": "Hijack"}),
        ("GET", f"/api/v1/admin/users/{agent_id}/profile", None),
        ("PUT", f"/api/v1/admin/users/{agent_id}/profile", profile_payload()),
        ("GET", f"/api/v1/admin/users/{agent_id}/preview", None),
    ):
        if body is None:
            response = await other_owner.request(method, path)
        else:
            response = await other_owner.request(method, path, json=body)
        assert response.status_code == 404, (method, path, response.text)


# --------------------------------------------------------------------------- #
# daily suggestion cap (429 at limit, resets at UTC midnight)
# --------------------------------------------------------------------------- #
async def test_daily_suggestion_cap_and_utc_midnight_reset(
    api_pair: ApiPair,
) -> None:
    make, session = api_pair
    owner = await register(make, org_name="Cap Co", email="owner@cap.test")
    agent_row = await add_user(owner, email="agent@cap.test", role="agent")
    agent_id = str(agent_row["id"])
    agent = await login(make, email="agent@cap.test")

    await put_profile(owner, agent_id, max_daily_suggestions=1)
    ticket = await owner.post(
        "/api/v1/tickets",
        json={"subject": "Printer jam", "body": "The office printer is jammed."},
    )
    ticket_id = ticket.json()["id"]

    first = await agent.post(f"/api/v1/tickets/{ticket_id}/suggestions", json={})
    assert first.status_code == 201, first.text

    second = await agent.post(f"/api/v1/tickets/{ticket_id}/suggestions", json={})
    assert second.status_code == 429, second.text
    detail = second.json()["detail"]
    assert "Daily suggestion limit reached (1 of 1)" in detail
    assert "00:00 UTC" in detail

    # The refused attempt wrote no suggestion row (quota/audit uncorrupted).
    ticket_detail = (await owner.get(f"/api/v1/tickets/{ticket_id}")).json()
    assert len(ticket_detail["suggestions"]) == 1

    # Move the only row to one second before 00:00 UTC today: the UTC-day
    # count drops to zero, so the next generation succeeds, then caps again.
    await reset_scope(session)
    moved = await session.execute(
        text(
            "UPDATE suggestions SET created_at = "
            "(date_trunc('day', now() AT TIME ZONE 'utc') AT TIME ZONE 'utc') "
            "- interval '1 second' "
            "WHERE requested_by = :user_id"
        ),
        {"user_id": agent_id},
    )
    assert moved.rowcount == 1
    await session.flush()

    after_midnight = await agent.post(f"/api/v1/tickets/{ticket_id}/suggestions", json={})
    assert after_midnight.status_code == 201, after_midnight.text

    capped_again = await agent.post(f"/api/v1/tickets/{ticket_id}/suggestions", json={})
    assert capped_again.status_code == 429, capped_again.text
    assert "Daily suggestion limit reached (1 of 1)" in capped_again.json()["detail"]

    # Without a cap, another agent can generate freely.
    other = await add_user(owner, email="nocap@cap.test", role="agent")
    assert other["profile"]["max_daily_suggestions"] is None
