from __future__ import annotations

from uuid import uuid4

from app.services import permissions as p


def test_is_internal_roles() -> None:
    assert p.is_internal("owner")
    assert p.is_internal("agent")
    assert not p.is_internal("requester")


def test_requester_sees_only_own_ticket() -> None:
    requester = uuid4()
    other = uuid4()
    assert p.can_view_ticket(role="requester", user_id=requester, requester_id=requester)
    assert not p.can_view_ticket(role="requester", user_id=requester, requester_id=other)
    # Anonymous intake tickets (no requester) are invisible to a requester.
    assert not p.can_view_ticket(role="requester", user_id=requester, requester_id=None)


def test_agents_and_owners_see_org_tickets() -> None:
    for role in ("agent", "owner"):
        assert p.can_view_ticket(role=role, user_id=uuid4(), requester_id=uuid4())
        assert p.can_view_ticket(role=role, user_id=uuid4(), requester_id=None)


def test_requester_can_only_touch_status() -> None:
    assert p.can_update_ticket(role="requester", fields={"status"})
    assert not p.can_update_ticket(role="requester", fields={"priority"})
    assert not p.can_update_ticket(role="requester", fields={"status", "assignee_id"})


def test_internal_roles_can_edit_every_ticket_field() -> None:
    fields = {"status", "priority", "team_id", "assignee_id"}
    assert p.can_update_ticket(role="agent", fields=fields)
    assert p.can_update_ticket(role="owner", fields=fields)


def test_requester_may_only_close() -> None:
    assert p.can_set_status(role="requester", new_status="closed")
    assert not p.can_set_status(role="requester", new_status="open")
    assert not p.can_set_status(role="requester", new_status="resolved")
    assert p.can_set_status(role="agent", new_status="resolved")


def test_internal_notes_are_internal_only() -> None:
    assert p.can_read_internal_notes("agent")
    assert p.can_read_internal_notes("owner")
    assert not p.can_read_internal_notes("requester")
    assert p.can_write_internal_note("agent")
    assert not p.can_write_internal_note("requester")


def test_admin_surfaces_are_owner_only() -> None:
    assert p.can_manage_teams("owner")
    assert not p.can_manage_teams("agent")
    assert not p.can_manage_teams("requester")
    assert p.can_manage_users("owner")
    assert not p.can_manage_users("agent")


def test_routing_is_agent_plus() -> None:
    assert p.can_route("agent")
    assert p.can_route("owner")
    assert not p.can_route("requester")
