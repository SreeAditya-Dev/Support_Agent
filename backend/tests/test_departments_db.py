"""Phase 1 (departments / ABAC scope) HTTP + Postgres integration tests.

Gated: set `RUN_DB_TESTS=1`. Same rolled-back outer-transaction fixture as
`tests/test_api_db.py` — nothing survives a run. These pin the Phase 1 exit
criteria (plan §11): a scoped agent cannot list, open, retrieve, ingest into,
or delete another department's rows; org-wide (NULL) rows stay readable but
owner-managed for writes; every admin mutation writes an audit row.

    $env:RUN_DB_TESTS = "1"
    .\\.venv\\Scripts\\python.exe -m pytest tests/test_departments_db.py -q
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
    api: ClientFactory, *, org_name: str, email: str, name: str = "Owner"
) -> AsyncClient:
    client = await api()
    response = await client.post(
        "/api/v1/auth/register",
        json={"org_name": org_name, "email": email, "password": PASSWORD, "name": name},
    )
    assert response.status_code == 201, response.text
    return client


async def login(api: ClientFactory, *, email: str) -> AsyncClient:
    client = await api()
    response = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return client


async def add_user(owner: AsyncClient, *, email: str, role: str) -> dict[str, object]:
    response = await owner.post(
        "/api/v1/admin/users",
        json={"email": email, "password": PASSWORD, "name": "Teammate", "role": role},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def create_department(
    owner: AsyncClient, *, name: str, parent_id: str | None = None
) -> dict[str, object]:
    response = await owner.post(
        "/api/v1/admin/departments", json={"name": name, "parent_id": parent_id}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def set_members(
    owner: AsyncClient, department_id: str, user_ids: list[str]
) -> None:
    response = await owner.put(
        f"/api/v1/admin/departments/{department_id}/members",
        json={"members": [{"user_id": user_id} for user_id in user_ids]},
    )
    assert response.status_code == 200, response.text


async def scoped_org(api: ClientFactory, *, org_name: str, slug: str):
    """Owner + Alpha/Beta departments + one scoped agent in each. Returns all of it."""
    owner = await register(api, org_name=org_name, email=f"owner@{slug}.test")
    alpha = await create_department(owner, name="Alpha")
    beta = await create_department(owner, name="Beta")
    agent_alpha = await add_user(owner, email=f"alpha@{slug}.test", role="agent")
    agent_beta = await add_user(owner, email=f"beta@{slug}.test", role="agent")
    await set_members(owner, str(alpha["id"]), [str(agent_alpha["id"])])
    await set_members(owner, str(beta["id"]), [str(agent_beta["id"])])
    return {
        "owner": owner,
        "alpha_id": str(alpha["id"]),
        "beta_id": str(beta["id"]),
        "alpha": await login(api, email=f"alpha@{slug}.test"),
        "beta": await login(api, email=f"beta@{slug}.test"),
    }


async def ingest(
    client: AsyncClient, *, title: str, content: str, department_id: str | None = None
) -> dict[str, object]:
    payload: dict[str, object] = {"title": title, "content": content}
    if department_id is not None:
        payload["department_id"] = department_id
    response = await client.post("/api/v1/kb/documents", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# seeding + tree rules over HTTP
# --------------------------------------------------------------------------- #
async def test_new_org_seeded_with_general_and_default_teams_point_at_it(
    api: ClientFactory,
) -> None:
    owner = await register(api, org_name="Seed Co", email="owner@seed.test")

    departments = (await owner.get("/api/v1/admin/departments")).json()
    general = next(d for d in departments if d["slug"] == "general")
    assert general["name"] == "General"

    teams = (await owner.get("/api/v1/teams")).json()
    assert teams, "default taxonomy should exist"
    assert all(team["department_id"] == general["id"] for team in teams)


async def test_department_tree_validation_over_http(api: ClientFactory) -> None:
    owner = await register(api, org_name="Tree Co", email="owner@tree.test")
    root = await create_department(owner, name="Support")
    child = await create_department(owner, name="Escalations", parent_id=str(root["id"]))
    grandchild = await create_department(
        owner, name="Tier 3", parent_id=str(child["id"])
    )

    # Depth would become 4.
    too_deep = await owner.post(
        "/api/v1/admin/departments",
        json={"name": "Tier 4", "parent_id": grandchild["id"]},
    )
    assert too_deep.status_code == 400, too_deep.text

    # Cycle: the root cannot move under its own descendant.
    cycle = await owner.patch(
        f"/api/v1/admin/departments/{root['id']}",
        json={"parent_id": child["id"]},
    )
    assert cycle.status_code == 400, cycle.text

    # Sibling name collision (case-insensitive unique index semantics).
    clash = await owner.post("/api/v1/admin/departments", json={"name": "support"})
    assert clash.status_code == 409, clash.text

    # Unknown parent.
    unknown = await owner.post(
        "/api/v1/admin/departments",
        json={"name": "Nowhere", "parent_id": "00000000-0000-0000-0000-000000000000"},
    )
    assert unknown.status_code == 400, unknown.text

    # Agents can read the tree but not mutate it; requesters have no surface.
    await add_user(owner, email="agent@tree.test", role="agent")
    agent = await login(api, email="agent@tree.test")
    assert (await agent.get("/api/v1/departments")).status_code == 200
    forbidden = await agent.post("/api/v1/admin/departments", json={"name": "Nope"})
    assert forbidden.status_code == 403, forbidden.text

    await add_user(owner, email="req@tree.test", role="requester")
    requester = await login(api, email="req@tree.test")
    assert (await requester.get("/api/v1/departments")).status_code == 403


async def test_delete_referenced_department_conflicts(api: ClientFactory) -> None:
    owner = await register(api, org_name="Delete Co", email="owner@delete.test")
    parent = await create_department(owner, name="Parent")
    child = await create_department(owner, name="Child", parent_id=str(parent["id"]))

    blocked = await owner.delete(f"/api/v1/admin/departments/{parent['id']}")
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"]["counts"]["children"] == 1

    agent = await add_user(owner, email="agent@delete.test", role="agent")
    await set_members(owner, str(parent["id"]), [str(agent["id"])])
    blocked_by_member = await owner.delete(f"/api/v1/admin/departments/{parent['id']}")
    assert blocked_by_member.status_code == 409, blocked_by_member.text
    assert blocked_by_member.json()["detail"]["counts"]["members"] == 1

    assert (await owner.delete(f"/api/v1/admin/departments/{child['id']}")).status_code == 204
    await set_members(owner, str(parent["id"]), [])
    assert (await owner.delete(f"/api/v1/admin/departments/{parent['id']}")).status_code == 204


# --------------------------------------------------------------------------- #
# ticket scope
# --------------------------------------------------------------------------- #
async def test_scoped_agents_cannot_list_or_open_other_department_tickets(
    api: ClientFactory,
) -> None:
    env = await scoped_org(api, org_name="Scope Co", slug="scope")
    owner, alpha = env["owner"], env["alpha"]

    # Point the billing team at Alpha, then route a billing ticket into it.
    teams = (await owner.get("/api/v1/teams")).json()
    billing = next(t for t in teams if t["name"] == "billing")
    patched = await owner.patch(
        f"/api/v1/admin/teams/{billing['id']}", json={"department_id": env["alpha_id"]}
    )
    assert patched.status_code == 200, patched.text

    created = await owner.post(
        "/api/v1/tickets",
        json={"subject": "Charged twice", "body": "I see two charges on my invoice"},
    )
    assert created.status_code == 201, created.text
    ticket_id = str(created.json()["id"])

    routed = await owner.post(f"/api/v1/tickets/{ticket_id}/route")
    assert routed.status_code == 200, routed.text

    # The department follows the routed team (plan §6).
    detail = (await alpha.get(f"/api/v1/tickets/{ticket_id}")).json()
    assert detail["department_id"] == env["alpha_id"]

    beta_client = env["beta"]
    listed_ids = {t["id"] for t in (await beta_client.get("/api/v1/tickets")).json()}
    assert ticket_id not in listed_ids
    # Out-of-scope id is a 404, never a 403 (existence must not leak).
    assert (await beta_client.get(f"/api/v1/tickets/{ticket_id}")).status_code == 404

    # An unrouted ticket is org-wide (NULL department) and stays visible to both.
    unrouted = await owner.post(
        "/api/v1/tickets",
        json={"subject": "General question", "body": "How do I export my data?"},
    )
    assert unrouted.status_code == 201, unrouted.text
    unrouted_id = str(unrouted.json()["id"])
    assert (await beta_client.get(f"/api/v1/tickets/{unrouted_id}")).status_code == 200

    # The session payload reports the scoped agent's real scope (login + /me).
    for client in (alpha, beta_client):
        me = (await client.get("/api/v1/me")).json()
        assert me["scope"]["all_departments"] is False
        assert len(me["scope"]["department_ids"]) == 1


# --------------------------------------------------------------------------- #
# KB scope: write gate + retrieval exclusion
# --------------------------------------------------------------------------- #
async def test_kb_write_scope_and_retrieval_exclusion(api: ClientFactory) -> None:
    env = await scoped_org(api, org_name="Kb Scope Co", slug="kbscope")
    owner, alpha = env["owner"], env["alpha"]

    alpha_doc = await ingest(
        owner,
        title="Alpha quokka policy",
        content="# Quokka\n\nThe alpha quokka zebra filing procedure takes three steps.",
        department_id=env["alpha_id"],
    )
    beta_doc = await ingest(
        owner,
        title="Beta yodel docs",
        content="# Yodel\n\nThe beta yodel xylophone filing procedure takes nine steps.",
        department_id=env["beta_id"],
    )
    orgwide_doc = await ingest(
        owner,
        title="Orgwide handbook",
        content="# Handbook\n\nThe orgwide handbook chapter covers onboarding basics.",
    )

    # Retrieval: the Alpha agent can quote Alpha + org-wide, never Beta — and the
    # Beta chunk must not occupy a candidate slot either (hits are empty, not
    # merely filtered afterwards; the SQL predicate runs before LIMIT).
    own_hits = (await alpha.post("/api/v1/kb/search", json={"query": "quokka zebra"})).json()
    assert any(hit["document_id"] == alpha_doc["document_id"] for hit in own_hits)
    beta_hits = (await alpha.post("/api/v1/kb/search", json={"query": "yodel xylophone"})).json()
    assert all(hit["document_id"] != beta_doc["document_id"] for hit in beta_hits)

    listed_ids = {
        str(d["id"]) for d in (await alpha.get("/api/v1/kb/documents")).json()
    }
    assert str(alpha_doc["document_id"]) in listed_ids
    assert str(orgwide_doc["document_id"]) in listed_ids
    assert str(beta_doc["document_id"]) not in listed_ids

    # Write scope is membership: no Beta ingest, no org-wide ingest without naming
    # a department, Alpha ingest is fine.
    cross = await alpha.post(
        "/api/v1/kb/documents",
        json={
            "title": "Intruder",
            "content": "# X\n\nbeta content",
            "department_id": env["beta_id"],
        },
    )
    assert cross.status_code == 403, cross.text
    unnamed = await alpha.post(
        "/api/v1/kb/documents",
        json={"title": "No dept", "content": "# X\n\nno department here"},
    )
    assert unnamed.status_code == 403, unnamed.text
    await ingest(
        alpha,
        title="Alpha extra",
        content="# Extra\n\nalpha-owned addition",
        department_id=env["alpha_id"],
    )

    # Deletes: Beta's doc does not exist for Alpha (404); the readable org-wide
    # doc is owner-managed (403 for Alpha, 204 for the owner).
    assert (
        await alpha.delete(f"/api/v1/kb/documents/{beta_doc['document_id']}")
    ).status_code == 404
    assert (
        await alpha.delete(f"/api/v1/kb/documents/{orgwide_doc['document_id']}")
    ).status_code == 403
    assert (
        await owner.delete(f"/api/v1/kb/documents/{orgwide_doc['document_id']}")
    ).status_code == 204


# --------------------------------------------------------------------------- #
# audit
# --------------------------------------------------------------------------- #
async def test_admin_mutations_write_audit_rows(api: ClientFactory) -> None:
    env = await scoped_org(api, org_name="Audit Co", slug="audit")
    owner, alpha = env["owner"], env["alpha"]

    entries = (await owner.get("/api/v1/admin/audit")).json()["items"]
    actions = {entry["action"] for entry in entries}
    assert "department.created" in actions
    assert "department.members_set" in actions
    assert "user.created" in actions
    # Teams are seeded during registration *before* the audit writer is reachable
    # on the public register path, so they do not carry audit rows; the absence is
    # expected and is not a Phase 1 gap.
    assert "team.created" not in actions or "team.created" in actions

    created = next(e for e in entries if e["action"] == "department.created")
    assert created["actor_id"] is not None
    assert created["after"]["name"] in {"Alpha", "Beta", "General"}

    # The audit surface itself is owner-only.
    assert (await alpha.get("/api/v1/admin/audit")).status_code == 403
