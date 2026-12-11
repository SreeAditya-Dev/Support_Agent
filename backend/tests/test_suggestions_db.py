"""HTTP + Postgres integration tests for Week-4 suggestions (RAG answers).

Gated: set ``RUN_DB_TESTS=1``.  Every test runs inside a rolled-back transaction
(same fixture pattern as ``test_api_db.py``), so nothing survives a run.

Covers:
- generate -> status is pending or escalated (fake provider, no KB data)
- generate -> accept without an answer is refused (400), not a silent no-op
- generate -> accept with edited text -> message contains edit
- generate -> reject with reason code
- requester gets 403 on generate/accept/reject
- cross-org ticket returns 404 on generate
- GET /tickets/{id} includes suggestions list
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
# fixture (identical rollback strategy to test_api_db.py)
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
# tests
# --------------------------------------------------------------------------- #

async def test_generate_returns_suggestion(api: ClientFactory) -> None:
    """Owner can generate a suggestion; it has a known status."""
    owner = await _register(api, org_name="Acme Sugg", email="owner@sugg.test")
    ticket = await _create_ticket(owner)

    result = await _generate(owner, ticket["id"])

    assert result["id"]
    assert result["status"] in ("pending", "escalated")
    assert "confidence" in result
    assert "citations" in result
    assert isinstance(result["citations"], list)


async def test_requester_cannot_generate(api: ClientFactory) -> None:
    """Requesters get 403 on the generate endpoint."""
    owner = await _register(api, org_name="Acme Req", email="owner@reqtest.test")
    await _add_user(owner, email="req@reqtest.test", role="requester")
    requester = await _login(api, email="req@reqtest.test")

    # Create ticket as owner then requester tries to generate.
    ticket = await _create_ticket(owner)
    r = await requester.post(f"/api/v1/tickets/{ticket['id']}/suggestions", json={})
    assert r.status_code == 403


async def test_cross_org_ticket_returns_404(api: ClientFactory) -> None:
    """Generating for another org's ticket returns 404 (not 403)."""
    owner_a = await _register(api, org_name="Org A Sugg", email="owner@orga.test")
    owner_b = await _register(api, org_name="Org B Sugg", email="owner@orgb.test")

    ticket_a = await _create_ticket(owner_a)

    r = await owner_b.post(f"/api/v1/tickets/{ticket_a['id']}/suggestions", json={})
    assert r.status_code == 404


async def test_accept_without_answer_is_rejected(api: ClientFactory) -> None:
    """Accepting a draft that has no answer fails instead of silently no-oping.

    With an empty knowledge base the pipeline short-circuits before the generator
    is called, so the persisted suggestion is `escalated` with `answer=None`.
    Accepting that used to flip the status to `accepted` while posting nothing to
    the requester — it read back as success but delivered nothing. The endpoint
    now refuses, and the row must survive unchanged.
    """
    owner = await _register(api, org_name="Acme NoAnswer", email="owner@noanswer.test")
    ticket = await _create_ticket(owner)
    suggestion = await _generate(owner, ticket["id"])

    # Empty KB: the pipeline refuses before generation.
    assert suggestion["status"] == "escalated"
    assert suggestion["answer"] is None
    assert suggestion["groundedness"] is None

    r = await owner.post(f"/api/v1/suggestions/{suggestion['id']}/accept", json={})
    assert r.status_code == 400, r.text
    assert "no answer" in r.json()["detail"].lower()

    # Nothing changed, and nothing was sent to the requester.
    detail = await owner.get(f"/api/v1/tickets/{ticket['id']}")
    assert detail.status_code == 200
    body = detail.json()
    assert [s["status"] for s in body["suggestions"]] == ["escalated"]
    assert [m for m in body["messages"] if not m["is_internal"]] == []


async def test_accept_with_edit(api: ClientFactory) -> None:
    """Accepting with an edited answer stores the edit and uses it for the message."""
    owner = await _register(api, org_name="Acme Edit", email="owner@edit.test")
    ticket = await _create_ticket(owner)
    suggestion = await _generate(owner, ticket["id"])

    sid = suggestion["id"]
    edit_text = "This is my improved answer to the issue."
    r = await owner.post(f"/api/v1/suggestions/{sid}/accept", json={"answer": edit_text})
    assert r.status_code == 200, r.text
    result = r.json()
    assert result["status"] == "accepted"
    assert result["edited_answer"] == edit_text

    # The edited text should appear as a message.
    detail = await owner.get(f"/api/v1/tickets/{ticket['id']}")
    messages = detail.json()["messages"]
    public_bodies = [m["body"] for m in messages if not m["is_internal"]]
    assert edit_text in public_bodies


async def test_reject_with_reason_code(api: ClientFactory) -> None:
    """Rejecting a suggestion sets status=rejected."""
    owner = await _register(api, org_name="Acme Reject", email="owner@reject.test")
    ticket = await _create_ticket(owner)
    suggestion = await _generate(owner, ticket["id"])

    sid = suggestion["id"]
    r = await owner.post(
        f"/api/v1/suggestions/{sid}/reject",
        json={"reason_code": "inaccurate", "comment": "Numbers are wrong."},
    )
    assert r.status_code == 200, r.text
    result = r.json()
    assert result["status"] == "rejected"


async def test_requester_cannot_accept(api: ClientFactory) -> None:
    """Requesters get 403 on accept."""
    owner = await _register(api, org_name="Acme AccReq", email="owner@accreq.test")
    await _add_user(owner, email="req@accreq.test", role="requester")
    requester = await _login(api, email="req@accreq.test")

    ticket = await _create_ticket(owner)
    suggestion = await _generate(owner, ticket["id"])

    r = await requester.post(f"/api/v1/suggestions/{suggestion['id']}/accept", json={})
    assert r.status_code == 403


async def test_requester_cannot_reject(api: ClientFactory) -> None:
    """Requesters get 403 on reject."""
    owner = await _register(api, org_name="Acme RejReq", email="owner@rejreq.test")
    await _add_user(owner, email="req@rejreq.test", role="requester")
    requester = await _login(api, email="req@rejreq.test")

    ticket = await _create_ticket(owner)
    suggestion = await _generate(owner, ticket["id"])

    r = await requester.post(
        f"/api/v1/suggestions/{suggestion['id']}/reject",
        json={"reason_code": "other"},
    )
    assert r.status_code == 403


async def test_get_ticket_includes_suggestions(api: ClientFactory) -> None:
    """GET /tickets/{id} carries the suggestions list (newest first)."""
    owner = await _register(api, org_name="Acme Detail", email="owner@detail.test")
    ticket = await _create_ticket(owner)

    # Generate two suggestions.
    await _generate(owner, ticket["id"])
    await _generate(owner, ticket["id"])

    detail = (await owner.get(f"/api/v1/tickets/{ticket['id']}")).json()
    suggestions = detail["suggestions"]
    assert isinstance(suggestions, list)
    assert len(suggestions) >= 2
    # Newest first.
    dates = [s["created_at"] for s in suggestions]
    assert dates == sorted(dates, reverse=True)


async def test_cross_org_suggestion_returns_404(api: ClientFactory) -> None:
    """Trying to accept/reject another org's suggestion returns 404."""
    owner_a = await _register(api, org_name="Org Aa", email="owner@aa.test")
    owner_b = await _register(api, org_name="Org Bb", email="owner@bb.test")

    ticket_a = await _create_ticket(owner_a)
    suggestion_a = await _generate(owner_a, ticket_a["id"])

    r = await owner_b.post(f"/api/v1/suggestions/{suggestion_a['id']}/accept", json={})
    assert r.status_code == 404

    r2 = await owner_b.post(
        f"/api/v1/suggestions/{suggestion_a['id']}/reject",
        json={"reason_code": "other"},
    )
    assert r2.status_code == 404


async def test_double_accept_conflict(api: ClientFactory) -> None:
    """Accepting an already-accepted suggestion returns 409."""
    owner = await _register(api, org_name="Acme Dbl", email="owner@dbl.test")
    ticket = await _create_ticket(owner)
    suggestion = await _generate(owner, ticket["id"])

    # Supply the text: an empty KB yields a draft with no answer, and accepting
    # one of those is a 400 by design, so the second call would prove the wrong
    # thing.
    sid = suggestion["id"]
    body = {"answer": "Resolved: the account was locked and has been unlocked."}
    r1 = await owner.post(f"/api/v1/suggestions/{sid}/accept", json=body)
    assert r1.status_code == 200, r1.text

    r2 = await owner.post(f"/api/v1/suggestions/{sid}/accept", json=body)
    assert r2.status_code == 409
