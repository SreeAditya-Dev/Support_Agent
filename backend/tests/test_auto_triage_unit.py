"""Auto-triage pipeline branches, offline: collaborators are replaced with fakes."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services import auto_triage as at
from app.services.budget import BudgetExceededError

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
    ("suggestion_status", "expected"),
    [("pending", at.DRAFTED), ("escalated", at.NO_DRAFT)],
)
async def test_a_supported_answer_is_drafted_and_an_unsupported_one_leaves_no_draft(
    monkeypatch: pytest.MonkeyPatch, suggestion_status: str, expected: str
) -> None:
    seen: dict[str, object] = {}

    async def fake_suggest(db: object, **kwargs: object) -> SimpleNamespace:
        seen.update(kwargs)
        return SimpleNamespace(status=suggestion_status)

    monkeypatch.setattr(at.tickets_repo, "list_messages", _async([]))
    monkeypatch.setattr(at, "_safe_suggest", fake_suggest)

    outcome = await at.triage_answer(None, org_id=ORG, ticket=_ticket())  # type: ignore[arg-type]

    assert outcome == expected
    # A system run is nobody's request (daily cap) and never reads restricted documents.
    assert seen["requested_by"] is None
    assert seen["scope"].allow_restricted is False  # type: ignore[attr-defined]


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
    monkeypatch.setattr(at, "read_flags", _async(at.TriageFlags(routing=True, draft=False)))
    monkeypatch.setattr(at, "BudgetService", _budget_service(spent=False))
    monkeypatch.setattr(at, "triage_route", route)
    monkeypatch.setattr(at, "_COMMIT_WAIT_SECONDS", 0)

    await at.run_in_background(ORG, ticket.id)

    assert len(lookups) == 4
    assert routed == [ticket]


def _budget_service(*, spent: bool) -> type:
    class StubBudgetService:
        def __init__(self, db: object) -> None: ...

        async def check_budget(self, org_id: object, *, enforce: bool = True) -> None:
            if spent:
                raise BudgetExceededError(None)  # type: ignore[arg-type]

    return StubBudgetService


async def test_a_spent_budget_leaves_the_ticket_for_an_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticket = _ticket()
    routed: list[object] = []

    class FakeSession:
        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

    async def route(db: object, *, org_id: object, ticket: object) -> at.RouteStage:
        routed.append(ticket)
        return at.RouteStage(at.ROUTED)

    monkeypatch.setattr(at, "get_sessionmaker", lambda: lambda: FakeSession())
    monkeypatch.setattr(at, "_load_ticket", _async(ticket))
    monkeypatch.setattr(at, "read_flags", _async(at.TriageFlags(routing=True, draft=True)))
    monkeypatch.setattr(at, "BudgetService", _budget_service(spent=True))
    monkeypatch.setattr(at, "triage_route", route)

    await at.run_in_background(ORG, ticket.id)

    assert routed == []  # no model call was made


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


async def test_scheduling_does_not_block_the_caller_and_keeps_the_task_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The request must be free to commit while the pipeline waits for that commit."""
    import asyncio

    started = asyncio.Event()
    release = asyncio.Event()

    async def run(org_id: object, ticket_id: object) -> None:
        started.set()
        await release.wait()

    monkeypatch.setattr(at, "run_in_background", run)

    at.schedule_inline(ORG, uuid4())  # returns at once although the run is still waiting

    await asyncio.wait_for(started.wait(), 1)
    assert len(at._running) == 1  # strong reference held
    release.set()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert at._running == set()
