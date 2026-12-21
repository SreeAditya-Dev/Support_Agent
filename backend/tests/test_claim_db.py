# ruff: noqa: F811  (the imported `api` fixture is re-bound as each test's parameter)
"""Atomic ticket claim, over HTTP + Postgres (rolled-back transaction).

Gated: set ``RUN_DB_TESTS=1``. Fixtures and helpers are the ones test_week5_db.py uses.
"""

from __future__ import annotations

import os

import pytest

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


async def test_second_agent_cannot_take_a_claimed_ticket(api: ClientFactory) -> None:
    owner = await _register(api, org_name="Acme Claim1", email="owner@claim1.test")
    await _add_user(owner, email="a@claim1.test", role="agent")
    await _add_user(owner, email="b@claim1.test", role="agent")
    first = await _login(api, email="a@claim1.test")
    second = await _login(api, email="b@claim1.test")
    ticket = await _create_ticket(owner)

    won = await first.post(f"/api/v1/tickets/{ticket['id']}/claim")
    lost = await second.post(f"/api/v1/tickets/{ticket['id']}/claim")

    assert won.status_code == 200
    assert lost.status_code == 409
    holder = (await owner.get(f"/api/v1/tickets/{ticket['id']}")).json()["assignee_id"]
    assert holder == won.json()["assignee_id"]  # the loser did not overwrite the winner


async def test_claiming_your_own_ticket_again_is_not_a_conflict(api: ClientFactory) -> None:
    owner = await _register(api, org_name="Acme Claim2", email="owner@claim2.test")
    ticket = await _create_ticket(owner)

    assert (await owner.post(f"/api/v1/tickets/{ticket['id']}/claim")).status_code == 200
    assert (await owner.post(f"/api/v1/tickets/{ticket['id']}/claim")).status_code == 200


async def test_a_requester_cannot_claim(api: ClientFactory) -> None:
    owner = await _register(api, org_name="Acme Claim3", email="owner@claim3.test")
    await _add_user(owner, email="req@claim3.test", role="requester")
    requester = await _login(api, email="req@claim3.test")
    ticket = await _create_ticket(owner)

    assert (await requester.post(f"/api/v1/tickets/{ticket['id']}/claim")).status_code in (403, 404)
