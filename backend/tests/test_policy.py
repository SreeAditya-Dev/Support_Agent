"""Exhaustive tests for the authorization policy.

The policy is pure, so these cover the whole matrix without a database. Two drift guards
live here: the parity block at the bottom (`app.services.permissions` must keep answering
exactly like `policy`) and the frontend contract test (the TypeScript capability union must
list exactly the backend catalog).
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest

from app.services import permissions as legacy
from app.services import policy

ALL_ROLES = ("owner", "agent", "requester")


# --------------------------------------------------------------------------- #
# catalog + presets
# --------------------------------------------------------------------------- #
def test_every_preset_key_exists_in_the_catalog() -> None:
    for role, capabilities in policy.ROLE_PRESETS.items():
        unknown = capabilities - set(policy.CAPABILITIES)
        assert not unknown, f"{role} preset grants unknown capabilities: {sorted(unknown)}"


def test_owner_holds_the_whole_catalog() -> None:
    assert policy.capabilities_for_role(policy.OWNER) == frozenset(policy.CAPABILITIES)


def test_owner_is_a_superset_of_the_other_roles() -> None:
    owner = policy.capabilities_for_role(policy.OWNER)
    assert owner >= policy.AGENT_CAPABILITIES
    assert owner >= policy.REQUESTER_CAPABILITIES


def test_admin_capabilities_are_owner_only_in_the_default_presets() -> None:
    admin = {key for key in policy.CAPABILITIES if key.startswith("admin:")}
    assert admin
    for role in (policy.AGENT, policy.REQUESTER):
        assert not (policy.capabilities_for_role(role) & admin)


def test_requester_preset_is_identity_scoped() -> None:
    capabilities = policy.capabilities_for_role(policy.REQUESTER)
    assert policy.TICKET_VIEW not in capabilities
    assert policy.TICKET_VIEW_OWN in capabilities
    assert policy.KB_READ not in capabilities


# --------------------------------------------------------------------------- #
# default deny
# --------------------------------------------------------------------------- #
def test_unknown_capability_is_denied_not_raised() -> None:
    subject = policy.subject_for_role(policy.OWNER)
    assert policy.allowed(subject, "ticket:delete_everything") is False


def test_unknown_role_holds_nothing() -> None:
    assert policy.capabilities_for_role("auditor") == frozenset()
    subject = policy.subject_for_role("auditor")
    assert subject.all_departments is False
    assert subject.knowledge_mode == "departments"


def test_admin_org_implies_every_admin_capability() -> None:
    expanded = policy.expand(frozenset({policy.ADMIN_ORG}))
    admin = {key for key in policy.CAPABILITIES if key.startswith("admin:")}
    assert admin <= expanded
    assert policy.TICKET_VIEW not in expanded


def test_expand_is_identity_without_admin_org() -> None:
    capabilities = frozenset({policy.TICKET_VIEW})
    assert policy.expand(capabilities) == capabilities


def test_internal_roles_start_with_org_wide_scope() -> None:
    for role in (policy.OWNER, policy.AGENT):
        subject = policy.subject_for_role(role)
        assert subject.all_departments is True
        assert subject.knowledge_mode == "all"


# --------------------------------------------------------------------------- #
# tickets
# --------------------------------------------------------------------------- #
def test_requester_sees_only_own_ticket() -> None:
    user_id = uuid4()
    subject = policy.subject_for_role(policy.REQUESTER, user_id=user_id)
    assert policy.can_view_ticket(subject, requester_id=user_id)
    assert not policy.can_view_ticket(subject, requester_id=uuid4())
    # Anonymous intake tickets are invisible to a requester.
    assert not policy.can_view_ticket(subject, requester_id=None)


def test_internal_roles_see_org_tickets() -> None:
    for role in (policy.OWNER, policy.AGENT):
        subject = policy.subject_for_role(role, user_id=uuid4())
        assert policy.can_view_ticket(subject, requester_id=uuid4())
        assert policy.can_view_ticket(subject, requester_id=None)


def test_department_scope_hides_other_departments() -> None:
    mine, theirs = uuid4(), uuid4()
    subject = replace(
        policy.subject_for_role(policy.AGENT, user_id=uuid4()),
        all_departments=False,
        department_ids=frozenset({mine}),
    )
    assert policy.can_view_ticket(subject, requester_id=None, department_id=mine)
    assert not policy.can_view_ticket(subject, requester_id=None, department_id=theirs)
    # Org-wide rows stay visible.
    assert policy.can_view_ticket(subject, requester_id=None, department_id=None)


def test_assignment_grants_ticket_visibility_only() -> None:
    mine, theirs = uuid4(), uuid4()
    agent_id = uuid4()
    subject = replace(
        policy.subject_for_role(policy.AGENT, user_id=agent_id),
        all_departments=False,
        knowledge_mode="departments",
        department_ids=frozenset({mine}),
        knowledge_department_ids=frozenset({mine}),
    )
    assert policy.can_view_ticket(
        subject, requester_id=None, assignee_id=agent_id, department_id=theirs
    )
    assert not policy.can_read_document(subject, department_id=theirs)


def test_requester_may_only_touch_status() -> None:
    subject = policy.subject_for_role(policy.REQUESTER, user_id=uuid4())
    assert policy.can_update_fields(subject, {"status"})
    assert not policy.can_update_fields(subject, {"priority"})
    assert not policy.can_update_fields(subject, {"status", "assignee_id"})


def test_internal_roles_can_edit_every_field() -> None:
    fields = {"status", "priority", "team_id", "assignee_id"}
    for role in (policy.OWNER, policy.AGENT):
        assert policy.can_update_fields(policy.subject_for_role(role), fields)


def test_requester_may_only_close() -> None:
    subject = policy.subject_for_role(policy.REQUESTER, user_id=uuid4())
    assert policy.can_set_status(subject, "closed")
    assert not policy.can_set_status(subject, "open")
    assert not policy.can_set_status(subject, "resolved")
    assert policy.can_set_status(policy.subject_for_role(policy.AGENT), "resolved")


def test_internal_notes_are_internal_only() -> None:
    for role in (policy.OWNER, policy.AGENT):
        assert policy.allowed(policy.subject_for_role(role), policy.TICKET_INTERNAL_NOTE)
    assert not policy.allowed(
        policy.subject_for_role(policy.REQUESTER), policy.TICKET_INTERNAL_NOTE
    )


def test_reroute_is_internal_only() -> None:
    assert policy.allowed(policy.subject_for_role(policy.AGENT), policy.TICKET_REROUTE)
    assert not policy.allowed(policy.subject_for_role(policy.REQUESTER), policy.TICKET_REROUTE)


def test_admin_capabilities_are_owner_only() -> None:
    owner = policy.subject_for_role(policy.OWNER)
    for capability in (policy.ADMIN_ROUTING, policy.ADMIN_USERS, policy.ADMIN_ORG):
        assert policy.allowed(owner, capability)
        for role in (policy.AGENT, policy.REQUESTER):
            assert not policy.allowed(policy.subject_for_role(role), capability)


# --------------------------------------------------------------------------- #
# knowledge
# --------------------------------------------------------------------------- #
def test_kb_read_requires_the_capability() -> None:
    requester = policy.subject_for_role(policy.REQUESTER, user_id=uuid4())
    assert not policy.can_read_document(requester, department_id=None)


def test_all_departments_knowledge_reads_everything() -> None:
    subject = policy.subject_for_role(policy.AGENT)  # knowledge_mode == "all"
    assert policy.can_read_document(subject, department_id=uuid4())


def test_department_knowledge_scope_excludes_other_departments() -> None:
    mine, theirs = uuid4(), uuid4()
    subject = replace(
        policy.subject_for_role(policy.AGENT),
        all_departments=False,
        knowledge_mode="departments",
        knowledge_department_ids=frozenset({mine}),
    )
    assert policy.can_read_document(subject, department_id=mine)
    assert policy.can_read_document(subject, department_id=None)
    assert not policy.can_read_document(subject, department_id=theirs)


def test_restricted_documents_need_the_restricted_capability() -> None:
    agent = policy.subject_for_role(policy.AGENT)
    assert policy.can_read_document(agent, department_id=None, classification="internal")
    assert not policy.can_read_document(agent, department_id=None, classification="restricted")

    owner = policy.subject_for_role(policy.OWNER)
    assert policy.can_read_document(owner, department_id=None, classification="restricted")


def test_write_scope_is_membership_not_knowledge() -> None:
    mine, theirs = uuid4(), uuid4()
    subject = replace(
        policy.subject_for_role(policy.AGENT),
        all_departments=False,
        department_ids=frozenset({mine}),
        knowledge_department_ids=frozenset({mine, theirs}),
    )
    assert policy.can_write_document(subject, policy.KB_INGEST, mine)
    assert not policy.can_write_document(subject, policy.KB_INGEST, theirs)
    # Knowledge scope still allows reading what it may not write.
    assert policy.can_read_document(subject, department_id=theirs)


def test_org_wide_writes_are_owner_only() -> None:
    subject = replace(
        policy.subject_for_role(policy.AGENT),
        all_departments=False,
        department_ids=frozenset({uuid4()}),
    )
    assert not policy.can_write_document(subject, policy.KB_INGEST, None)
    assert policy.can_write_document(policy.subject_for_role(policy.OWNER), policy.KB_INGEST, None)


def test_agent_cannot_delete_without_the_capability() -> None:
    agent = policy.subject_for_role(policy.AGENT)
    assert policy.can_write_document(agent, policy.KB_INGEST, uuid4())
    assert not policy.can_write_document(agent, policy.KB_DELETE, uuid4())


def test_write_predicate_rejects_read_capabilities() -> None:
    with pytest.raises(ValueError):
        policy.can_write_document(policy.subject_for_role(policy.OWNER), policy.KB_READ, None)


# --------------------------------------------------------------------------- #
# legacy shim parity (drift guard)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("role", ALL_ROLES)
def test_permissions_shim_matches_policy(role: str) -> None:
    user_id, other = uuid4(), uuid4()
    subject = policy.subject_for_role(role, user_id=user_id)

    assert legacy.is_internal(role) == policy.allowed(subject, policy.TICKET_VIEW)
    assert legacy.can_route(role) == policy.allowed(subject, policy.TICKET_REROUTE)
    assert legacy.can_manage_teams(role) == policy.allowed(subject, policy.ADMIN_ROUTING)
    assert legacy.can_manage_users(role) == policy.allowed(subject, policy.ADMIN_USERS)
    assert legacy.can_read_internal_notes(role) == policy.allowed(
        subject, policy.TICKET_INTERNAL_NOTE
    )
    assert legacy.can_write_internal_note(role) == policy.allowed(
        subject, policy.TICKET_INTERNAL_NOTE
    )

    for requester_id in (None, user_id, other):
        assert legacy.can_view_ticket(
            role=role, user_id=user_id, requester_id=requester_id
        ) == policy.can_view_ticket(subject, requester_id=requester_id)

    for fields in ({"status"}, {"priority"}, {"status", "assignee_id"}):
        assert legacy.can_update_ticket(role=role, fields=fields) == policy.can_update_fields(
            subject, fields
        )

    for new_status in ("closed", "open", "resolved"):
        assert legacy.can_set_status(
            role=role, new_status=new_status
        ) == policy.can_set_status(subject, new_status)


# --------------------------------------------------------------------------- #
# cross-stack contract (drift guard)
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# Phase 1: membership-derived scope (subject_for_user + scope dataclasses)
# --------------------------------------------------------------------------- #
def test_owner_is_always_org_wide_even_with_memberships() -> None:
    subject = policy.subject_for_user(
        policy.OWNER, user_id=uuid4(), department_ids=frozenset({uuid4()})
    )
    assert subject.all_departments is True
    assert subject.knowledge_mode == "all"
    assert subject.knowledge_department_ids == frozenset()


def test_unscoped_internal_user_stays_org_wide() -> None:
    # Landing migration 0008 must hide nothing: no membership rows == today's behaviour.
    for role in (policy.OWNER, policy.AGENT):
        subject = policy.subject_for_user(role, user_id=uuid4())
        assert subject.all_departments is True
        assert subject.knowledge_mode == "all"


def test_scoped_agent_narrows_ticket_and_knowledge_scope_to_membership() -> None:
    mine, other = uuid4(), uuid4()
    subject = policy.subject_for_user(
        policy.AGENT,
        user_id=uuid4(),
        department_ids=frozenset({mine}),
        lead_department_ids=frozenset({mine}),
    )
    assert subject.all_departments is False
    assert subject.department_ids == frozenset({mine})
    assert subject.lead_department_ids == frozenset({mine})
    assert subject.knowledge_mode == "departments"
    assert subject.knowledge_department_ids == frozenset({mine})
    # Assignment grants ticket visibility, never knowledge (plan §4.3): another
    # department's ticket is invisible until it is assigned to this agent.
    assignee = subject.user_id
    assert not policy.can_view_ticket(subject, requester_id=None, department_id=other)
    assert policy.can_view_ticket(
        subject, requester_id=None, assignee_id=assignee, department_id=other
    )
    assert not policy.can_read_document(subject, department_id=other)


def test_requester_is_never_org_wide() -> None:
    subject = policy.subject_for_user(
        policy.REQUESTER, user_id=uuid4(), department_ids=frozenset({uuid4()})
    )
    assert subject.all_departments is False


def test_ticket_and_retrieval_scopes_derive_from_subject() -> None:
    mine = uuid4()
    agent = policy.subject_for_user(policy.AGENT, user_id=uuid4(), department_ids=frozenset({mine}))
    ticket_scope = policy.ticket_scope(agent)
    assert ticket_scope.all_departments is False
    assert ticket_scope.department_ids == frozenset({mine})
    retrieval = policy.retrieval_scope(agent)
    assert retrieval.all_departments is False
    assert retrieval.department_ids == frozenset({mine})
    # Agent preset has no kb:read_restricted; the owner's does.
    assert retrieval.allow_restricted is False
    owner_retrieval = policy.retrieval_scope(policy.subject_for_user(policy.OWNER, user_id=uuid4()))
    assert owner_retrieval.all_departments is True
    assert owner_retrieval.allow_restricted is True


FRONTEND_TYPES = Path(__file__).resolve().parents[2] / "frontend" / "lib" / "api.ts"


def test_frontend_capability_union_matches_the_catalog() -> None:
    """The TS union and the Python catalog are separate files with no build-time link.

    A capability the API grants but the UI does not know (or vice versa) is a silent
    authorization bug — a permission check that can never match. This test is the link.
    """
    if not FRONTEND_TYPES.exists():
        pytest.skip("frontend is not checked out")
    source = FRONTEND_TYPES.read_text(encoding="utf-8")
    declaration = re.search(r"export type Capability =([^;]+);", source, re.DOTALL)
    assert declaration is not None, "Capability union not found in frontend/lib/api.ts"
    declared = set(re.findall(r'"([^"]+)"', declaration.group(1)))
    assert declared == set(policy.CAPABILITIES)

