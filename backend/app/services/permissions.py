"""Role constants and role-level permission shims.

The rules themselves live in `app.services.policy` — the single source of truth. This
module exists so the existing call sites (which pass a role string, not a Subject) keep
working unchanged during the migration, and it gets thinner as Phase 1/2 move call sites
to capability checks.

Every function here is a delegation, not a second implementation. If a rule needs to
change, change it in `policy.py`.
"""

from __future__ import annotations

from uuid import UUID

from app.services import policy

OWNER = policy.OWNER
AGENT = policy.AGENT
REQUESTER = policy.REQUESTER

# Kept for backwards compatibility; capability checks no longer branch on it.
INTERNAL_ROLES = frozenset({OWNER, AGENT})

REQUESTER_EDITABLE_FIELDS = policy.REQUESTER_EDITABLE_FIELDS
REQUESTER_ALLOWED_STATUSES = policy.REQUESTER_ALLOWED_STATUSES


def _subject(role: str, user_id: UUID | None = None) -> policy.Subject:
    return policy.subject_for_role(role, user_id=user_id)


def is_internal(role: str) -> bool:
    """Owner/agent: sees the whole org (tickets, internal notes, teams)."""
    return policy.allowed(_subject(role), policy.TICKET_VIEW)


def can_view_ticket(*, role: str, user_id: UUID, requester_id: UUID | None) -> bool:
    return policy.can_view_ticket(_subject(role, user_id), requester_id=requester_id)


def can_update_ticket(*, role: str, fields: set[str]) -> bool:
    return policy.can_update_fields(_subject(role), fields)


def can_set_status(*, role: str, new_status: str) -> bool:
    return policy.can_set_status(_subject(role), new_status)


def can_write_internal_note(role: str) -> bool:
    return policy.allowed(_subject(role), policy.TICKET_INTERNAL_NOTE)


def can_read_internal_notes(role: str) -> bool:
    return policy.allowed(_subject(role), policy.TICKET_INTERNAL_NOTE)


def can_route(role: str) -> bool:
    return policy.allowed(_subject(role), policy.TICKET_REROUTE)


def can_manage_teams(role: str) -> bool:
    return policy.allowed(_subject(role), policy.ADMIN_ROUTING)


def can_manage_users(role: str) -> bool:
    return policy.allowed(_subject(role), policy.ADMIN_USERS)
