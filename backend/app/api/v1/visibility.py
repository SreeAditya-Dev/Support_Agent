"""Ticket visibility for the API layer — one 404 policy, applied everywhere.

Every endpoint that addresses a ticket by id needs the same three decisions, and
they are easy to half-apply: which narrowing the caller's role uses, whether the
row is in scope, and whether a miss is 404 or 403. This module is the single
place they are made, so `tickets.py` and `suggestions.py` cannot drift apart.

**404, never 403.** An out-of-tenant id has always returned 404 so a caller cannot
probe which UUIDs exist; an out-of-department id gets the same treatment (plan
§4.4, "object: out-of-scope id → 404").
"""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import Ticket, User
from app.repositories import tickets as tickets_repo
from app.services.permissions import REQUESTER
from app.services.policy import TicketScope


def requester_scope(
    user: User, subject_scope: TicketScope | None
) -> tuple[UUID | None, TicketScope | None]:
    """Split the caller into the two mutually exclusive narrowings.

    Requesters are narrowed by `requester_id`; internal users by department scope.
    Handing a requester a `TicketScope` would AND a department predicate on top of
    "my own tickets" and hide tickets they own (see `tickets_repo.visibility_filters`).
    Returning both values from one function makes the pairing impossible to
    half-apply.
    """
    if user.role == REQUESTER:
        return user.id, None
    return None, subject_scope


async def visible_ticket(
    db: AsyncSession,
    user: User,
    ticket_id: UUID,
    scope: TicketScope | None,
    *,
    include_embedding: bool = False,
) -> Ticket:
    """Fetch a ticket the caller is allowed to see, or raise 404."""
    requester_id, department_scope = requester_scope(user, scope)
    ticket = await tickets_repo.get_ticket(
        db,
        org_id=user.org_id,
        ticket_id=ticket_id,
        requester_id=requester_id,
        scope=department_scope,
        include_embedding=include_embedding,
    )
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    return ticket
