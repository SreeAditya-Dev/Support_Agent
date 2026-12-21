# ruff: noqa: F811  (the imported `api` fixture is re-bound as each test's parameter)
"""Owner switch and ticket-creation hook, over HTTP + Postgres (rolled-back transaction).

Gated: set ``RUN_DB_TESTS=1``. The fixture and helpers are the ones test_week5_db.py uses.
"""

from __future__ import annotations

import os
from uuid import UUID

import pytest

from app.services import auto_triage
from tests.test_week5_db import (  # noqa: F401  (api is a pytest fixture)
    ClientFactory,
    _add_user,
    _create_ticket,
    _login,
    _register,
    api,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_DB_TESTS") != "1",
    reason="Postgres integration tests are opt-in: set RUN_DB_TESTS=1",
)


async def test_only_the_owner_can_flip_the_switch_and_the_change_is_audited(
    api: ClientFactory,
) -> None:
    owner = await _register(api, org_name="Acme AutoT1", email="owner@autot1.test")
    await _add_user(owner, email="agent@autot1.test", role="agent")
    agent = await _login(api, email="agent@autot1.test")

    denied = await agent.put("/api/v1/admin/auto-triage", json={"routing": True, "draft": True})
    assert denied.status_code == 403

    r = await owner.put("/api/v1/admin/auto-triage", json={"routing": True, "draft": False})
    assert r.status_code == 200
    assert r.json() == {"routing": True, "draft": False}

    overview = (await owner.get("/api/v1/admin/overview")).json()
    assert overview["auto_triage"] == {"routing": True, "draft": False}
    audit = (await owner.get("/api/v1/admin/audit")).json()
    assert "auto_triage.changed" in str(audit)


async def test_a_new_ticket_starts_auto_triage_only_when_a_switch_is_on(
    api: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[tuple[UUID, UUID]] = []

    async def record(org_id: UUID, ticket_id: UUID) -> None:
        started.append((org_id, ticket_id))

    monkeypatch.setattr(auto_triage, "run_in_background", record)
    owner = await _register(api, org_name="Acme AutoT2", email="owner@autot2.test")

    await _create_ticket(owner)
    assert started == []  # off by default

    await owner.put("/api/v1/admin/auto-triage", json={"routing": True, "draft": True})
    ticket = await _create_ticket(owner)
    assert [str(t) for _, t in started] == [ticket["id"]]

    await owner.put("/api/v1/admin/auto-triage", json={"routing": False, "draft": False})
    await _create_ticket(owner)
    assert len(started) == 1


async def test_the_unassigned_filter_hides_tickets_an_agent_has_claimed(
    api: ClientFactory,
) -> None:
    owner = await _register(api, org_name="Acme AutoT3", email="owner@autot3.test")
    me = (await owner.get("/api/v1/me")).json()["user"]["id"]
    mine = await _create_ticket(owner, subject="Claimed")
    waiting = await _create_ticket(owner, subject="Waiting")

    r = await owner.patch(f"/api/v1/tickets/{mine['id']}", json={"assignee_id": me})
    assert r.status_code == 200

    listed = (await owner.get("/api/v1/tickets", params={"unassigned": "true"})).json()
    assert [t["id"] for t in listed] == [waiting["id"]]
