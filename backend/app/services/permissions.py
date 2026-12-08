"""Pure RBAC rules.

Keeping these as plain functions (no DB, no FastAPI) means the permission model
can be unit-tested exhaustively and is applied identically in every endpoint.
Week 7 replaces the "application-level scoping" half with Postgres RLS, but the
role rules below stay.
"""

from __future__ import annotations

from uuid import UUID

OWNER = "owner"
AGENT = "agent"
REQUESTER = "requester"

INTERNAL_ROLES = frozenset({OWNER, AGENT})
# Fields a requester is allowed to touch on their own ticket.
REQUESTER_EDITABLE_FIELDS = frozenset({"status"})
REQUESTER_ALLOWED_STATUSES = frozenset({"closed"})


def is_internal(role: str) -> bool:
    """Owner/agent: sees the whole org (tickets, internal notes, teams)."""
    return role in INTERNAL_ROLES


def can_view_ticket(*, role: str, user_id: UUID, requester_id: UUID | None) -> bool:
    if is_internal(role):
        return True
    return requester_id is not None and requester_id == user_id


def can_update_ticket(*, role: str, fields: set[str]) -> bool:
    if is_internal(role):
        return True
    return fields <= REQUESTER_EDITABLE_FIELDS


def can_set_status(*, role: str, new_status: str) -> bool:
    if is_internal(role):
        return True
    return new_status in REQUESTER_ALLOWED_STATUSES


def can_write_internal_note(role: str) -> bool:
    return is_internal(role)


def can_read_internal_notes(role: str) -> bool:
    return is_internal(role)


def can_route(role: str) -> bool:
    return is_internal(role)


def can_manage_teams(role: str) -> bool:
    return role == OWNER


def can_manage_users(role: str) -> bool:
    return role == OWNER
