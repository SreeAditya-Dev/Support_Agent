"""Auto-triage pipeline branches, offline: collaborators are replaced with fakes."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services import auto_triage as at

ORG = uuid4()


def _ticket() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        subject="Charged twice",
        body="b",
        assignee_id=None,
        status="new",
        department_id=None,
    )


def _async(value):  # type: ignore[no-untyped-def]
    async def fn(*args, **kwargs):  # type: ignore[no-untyped-def]
        return value

    return fn


async def test_a_ticket_with_a_decision_is_not_routed_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(at.routing_repo, "latest_for_ticket", _async(object()))

    async def boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("routed twice")

    monkeypatch.setattr(at, "route_and_assign", boom)

    stage = await at.triage_route(None, org_id=ORG, ticket=_ticket())  # type: ignore[arg-type]

    assert stage.outcome == at.ALREADY_TRIAGED
    assert not stage.needs_answer


@pytest.mark.parametrize(
    ("decision", "outcome", "needs_answer"),
    [("auto", at.ROUTED, True), ("review", at.ROUTED, True), ("human", at.HUMAN_QUEUE, False)],
)
async def test_only_confident_routes_go_on_to_the_answer_stage(
    monkeypatch: pytest.MonkeyPatch, decision: str, outcome: str, needs_answer: bool
) -> None:
    monkeypatch.setattr(at.routing_repo, "latest_for_ticket", _async(None))
    monkeypatch.setattr(at, "route_and_assign", _async(SimpleNamespace(decision=decision)))

    stage = await at.triage_route(None, org_id=ORG, ticket=_ticket())  # type: ignore[arg-type]

    assert stage.outcome == outcome
    assert stage.needs_answer is needs_answer


@pytest.mark.parametrize(
    ("suggestion_status", "expected", "escalates"),
    [("pending", at.DRAFTED, False), ("escalated", at.ESCALATED, True)],
)
async def test_a_supported_answer_is_drafted_and_an_unsupported_one_escalates(
    monkeypatch: pytest.MonkeyPatch, suggestion_status: str, expected: str, escalates: bool
) -> None:
    seen: dict[str, object] = {}
    escalated: list[object] = []

    async def fake_suggest(db: object, **kwargs: object) -> SimpleNamespace:
        seen.update(kwargs)
        return SimpleNamespace(status=suggestion_status)

    async def fake_escalate(db: object, **kwargs: object) -> None:
        escalated.append(kwargs["ticket"])

    monkeypatch.setattr(at.tickets_repo, "list_messages", _async([]))
    monkeypatch.setattr(at, "_safe_suggest", fake_suggest)
    monkeypatch.setattr(at, "_escalate", fake_escalate)

    outcome = await at.triage_answer(None, org_id=ORG, ticket=_ticket())  # type: ignore[arg-type]

    assert outcome == expected
    assert bool(escalated) is escalates
    # A system run is nobody's request (daily cap) and never reads restricted documents.
    assert seen["requested_by"] is None
    assert seen["scope"].allow_restricted is False  # type: ignore[attr-defined]


async def test_escalation_hands_the_ticket_to_a_human_with_an_internal_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    messages: list[dict[str, object]] = []
    escalations: list[dict[str, object]] = []

    async def create_message(db: object, **kwargs: object) -> None:
        messages.append(kwargs)

    async def create_escalation(db: object, **kwargs: object) -> None:
        escalations.append(kwargs)

    async def flush() -> None:
        return None

    refreshed: list[object] = []

    async def refresh(instance: object) -> None:
        refreshed.append(instance)

    monkeypatch.setattr(at.tickets_repo, "latest_confidence", _async(0.82))
    monkeypatch.setattr(at.tickets_repo, "create_message", create_message)
    monkeypatch.setattr(at.escalations_repo, "create_escalation", create_escalation)
    ticket = _ticket()

    db = SimpleNamespace(flush=flush, refresh=refresh)

    await at._escalate(db, org_id=ORG, ticket=ticket)  # type: ignore[arg-type]

    assert refreshed == [ticket]  # re-read first: a rolled-back session expires the instance
    assert ticket.status == "escalated"
    assert messages[0]["is_internal"] is True
    assert "0.82" in str(messages[0]["body"])
    assert escalations[0]["reason"] == "insufficient_context"


async def test_the_background_run_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> None:
        raise RuntimeError("database is down")

    monkeypatch.setattr(at, "get_sessionmaker", broken)

    await at.run_in_background(ORG, uuid4())  # must swallow: the ticket is already saved


async def test_the_background_run_waits_for_the_ticket_to_be_committed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Background tasks start before the request commits, so the first lookups find nothing."""
    ticket = _ticket()
    lookups: list[int] = []
    routed: list[object] = []

    class FakeSession:
        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

        async def commit(self) -> None:
            return None

    async def load(db: object, org_id: object, ticket_id: object) -> SimpleNamespace | None:
        lookups.append(1)
        return ticket if len(lookups) > 3 else None  # visible from the 4th attempt

    async def route(db: object, *, org_id: object, ticket: object) -> at.RouteStage:
        routed.append(ticket)
        return at.RouteStage(at.HUMAN_QUEUE)

    monkeypatch.setattr(at, "get_sessionmaker", lambda: lambda: FakeSession())
    monkeypatch.setattr(at, "_load_ticket", load)
    monkeypatch.setattr(at, "is_enabled", _async(True))
    monkeypatch.setattr(at, "triage_route", route)
    monkeypatch.setattr(at, "_COMMIT_WAIT_SECONDS", 0)

    await at.run_in_background(ORG, ticket.id)

    assert len(lookups) == 4
    assert routed == [ticket]


def test_a_system_draft_only_sees_org_wide_and_the_ticket_department_knowledge() -> None:
    department = uuid4()

    scoped = at.draft_scope(SimpleNamespace(department_id=department))  # type: ignore[arg-type]
    unscoped = at.draft_scope(SimpleNamespace(department_id=None))  # type: ignore[arg-type]

    assert scoped.all_departments is False
    assert scoped.department_ids == frozenset({department})
    assert unscoped.all_departments is False
    assert unscoped.department_ids == frozenset()
    assert scoped.allow_restricted is False
    assert unscoped.allow_restricted is False
