"""Ticket + message endpoints, backed by Postgres (Week 1).

Every handler derives `org_id` from the session — never from the request body —
and every repository call is org-scoped. Requesters are additionally filtered
by `requester_id` and never see internal notes.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, DbSession
from app.domain.models import Ticket as TicketModel
from app.domain.models import User
from app.domain.schemas import (
    MessageCreate,
    MessageRead,
    RouteRequest,
    RouteResponse,
    RoutingInfo,
    SuggestionRead,
    Ticket,
    TicketChannel,
    TicketCreate,
    TicketDetail,
    TicketPatch,
    TicketPriority,
    TicketStatus,
)
from app.repositories import routing as routing_repo
from app.repositories import suggestions as suggestions_repo
from app.repositories import teams as teams_repo
from app.repositories import tickets as tickets_repo
from app.repositories import users as users_repo
from app.services.permissions import (
    REQUESTER,
    can_read_internal_notes,
    can_route,
    can_set_status,
    can_update_ticket,
    can_write_internal_note,
)
from app.services.routing import route_ticket

router = APIRouter(tags=["tickets"])


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _ticket_read(ticket: TicketModel, team_name: str | None, confidence: float | None) -> Ticket:
    return Ticket(
        id=ticket.id,
        subject=ticket.subject,
        body=ticket.body,
        status=TicketStatus(ticket.status),
        channel=TicketChannel(ticket.channel),
        team=team_name,
        confidence=confidence,
        created_at=ticket.created_at,
    )


async def _detail(db: AsyncSession, user: User, ticket: TicketModel) -> TicketDetail:
    team_name = await tickets_repo.team_name_for(
        db, org_id=user.org_id, team_id=ticket.team_id
    )
    confidence = await tickets_repo.latest_confidence(
        db, org_id=user.org_id, ticket_id=ticket.id
    )
    messages = await tickets_repo.list_messages(
        db,
        org_id=user.org_id,
        ticket_id=ticket.id,
        include_internal=can_read_internal_notes(user.role),
    )
    decision = await routing_repo.latest_for_ticket(
        db, org_id=user.org_id, ticket_id=ticket.id
    )
    suggestion_rows = await suggestions_repo.list_for_ticket(
        db, org_id=user.org_id, ticket_id=ticket.id
    )

    return TicketDetail(
        **_ticket_read(ticket, team_name, confidence).model_dump(),
        priority=TicketPriority(ticket.priority) if ticket.priority else None,
        requester_id=ticket.requester_id,
        assignee_id=ticket.assignee_id,
        team_id=ticket.team_id,
        language=ticket.language,
        resolved_at=ticket.resolved_at,
        messages=[MessageRead.model_validate(message) for message in messages],
        routing=(
            RoutingInfo(
                model=decision.model,
                predicted_team=decision.predicted_team,
                confidence=decision.confidence,
                created_at=decision.created_at,
            )
            if decision is not None
            else None
        ),
        suggestions=[SuggestionRead.model_validate(s) for s in suggestion_rows],
    )


async def _visible_ticket(db: AsyncSession, user: User, ticket_id: UUID) -> TicketModel:
    """Fetch a ticket the caller is allowed to see, or 404.

    404 (not 403) for another tenant's ticket on purpose: a 403 would confirm
    that the UUID exists.
    """
    ticket = await tickets_repo.get_ticket(
        db,
        org_id=user.org_id,
        ticket_id=ticket_id,
        requester_id=user.id if user.role == REQUESTER else None,
    )
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    return ticket


# --------------------------------------------------------------------------- #
# CRUD
# --------------------------------------------------------------------------- #
@router.post("/tickets", response_model=TicketDetail, status_code=status.HTTP_201_CREATED)
async def create_ticket(
    payload: TicketCreate,
    user: CurrentUser,
    db: DbSession,
) -> TicketDetail:
    requester_id = user.id
    if payload.requester_email is not None and user.role != REQUESTER:
        # Agent/owner may open a ticket on behalf of an existing user in the org.
        target = await users_repo.get_user_by_email(
            db, org_id=user.org_id, email=str(payload.requester_email)
        )
        if target is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="requester_email does not match a user in this organization",
            )
        requester_id = target.id

    ticket = await tickets_repo.create_ticket(
        db,
        org_id=user.org_id,
        requester_id=requester_id,
        subject=payload.subject,
        body=payload.body,
        channel=payload.channel.value,
    )
    return await _detail(db, user, ticket)


@router.get("/tickets", response_model=list[Ticket])
async def list_tickets(
    user: CurrentUser,
    db: DbSession,
    status: TicketStatus | None = None,
    team_id: UUID | None = None,
    assignee_id: UUID | None = None,
    needs_review: bool | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[Ticket]:
    rows = await tickets_repo.list_tickets(
        db,
        org_id=user.org_id,
        requester_id=user.id if user.role == REQUESTER else None,
        status=status.value if status is not None else None,
        team_id=team_id,
        assignee_id=assignee_id,
        needs_review=needs_review,
        limit=limit,
    )
    return [_ticket_read(ticket, team_name, confidence) for ticket, team_name, confidence in rows]


@router.get("/tickets/{ticket_id}", response_model=TicketDetail)
async def get_ticket(ticket_id: UUID, user: CurrentUser, db: DbSession) -> TicketDetail:
    ticket = await _visible_ticket(db, user, ticket_id)
    return await _detail(db, user, ticket)


@router.patch("/tickets/{ticket_id}", response_model=TicketDetail)
async def update_ticket(
    ticket_id: UUID,
    payload: TicketPatch,
    user: CurrentUser,
    db: DbSession,
) -> TicketDetail:
    ticket = await _visible_ticket(db, user, ticket_id)

    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        return await _detail(db, user, ticket)

    if "status" in changes and changes["status"] is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="status cannot be null"
        )
    if not can_update_ticket(role=user.role, fields=set(changes)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Requesters may only close their own tickets",
        )
    if "status" in changes and not can_set_status(
        role=user.role, new_status=str(changes["status"])
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Requesters may only set status to 'closed'",
        )

    if changes.get("team_id") is not None and (
        await teams_repo.get_team(db, org_id=user.org_id, team_id=changes["team_id"]) is None
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="team_id does not belong to this organization",
        )
    if changes.get("assignee_id") is not None and (
        await users_repo.get_user(db, org_id=user.org_id, user_id=changes["assignee_id"]) is None
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="assignee_id does not belong to this organization",
        )

    tickets_repo.apply_update(ticket, changes)
    await db.flush()
    return await _detail(db, user, ticket)


# --------------------------------------------------------------------------- #
# messages
# --------------------------------------------------------------------------- #
@router.post(
    "/tickets/{ticket_id}/messages",
    response_model=MessageRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_message(
    ticket_id: UUID,
    payload: MessageCreate,
    user: CurrentUser,
    db: DbSession,
) -> MessageRead:
    if payload.is_internal and not can_write_internal_note(user.role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only agents and owners can write internal notes",
        )

    ticket = await _visible_ticket(db, user, ticket_id)
    message = await tickets_repo.create_message(
        db,
        org_id=user.org_id,
        ticket_id=ticket.id,
        author_id=user.id,
        role=user.role,
        body=payload.body.strip(),
        is_internal=payload.is_internal,
    )
    if message is None:  # ticket vanished between the read and the insert
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    return MessageRead.model_validate(message)


# --------------------------------------------------------------------------- #
# routing
# --------------------------------------------------------------------------- #
@router.post("/tickets/{ticket_id}/route", response_model=RouteResponse)
async def route_existing_ticket(
    ticket_id: UUID,
    user: CurrentUser,
    db: DbSession,
) -> RouteResponse:
    if not can_route(user.role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only agents and owners can route"
        )

    ticket = await tickets_repo.get_ticket(db, org_id=user.org_id, ticket_id=ticket_id)
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")

    # Build org taxonomy from the DB; fall back to defaults when the org has no teams.
    org_teams_list = await teams_repo.list_teams(db, org_id=user.org_id, include_inactive=False)
    org_taxonomy: dict[str, str] | None = None
    if org_teams_list:
        org_taxonomy = {
            t.name: (t.description or t.name) for t in org_teams_list
        }

    result = await route_ticket(
        RouteRequest(subject=ticket.subject, body=ticket.body),
        teams=org_taxonomy,
    )

    # Persist evidence envelope in the probabilities JSONB column.
    evidence: dict[str, object] = {
        **result.probabilities,
        "in_scope": result.in_scope,
        "severity": result.severity,
        "churn_risk": result.churn_risk,
        "margin": result.margin,
        "decision": result.decision,
        "fallback_stage": result.fallback_stage,
    }

    # Assignment: only auto/review bands set team_id; human band leaves it intact.
    if result.decision in ("auto", "review"):
        team = await teams_repo.get_team_by_name(db, org_id=user.org_id, name=result.team)
        if team is not None:
            ticket.team_id = team.id

    await routing_repo.record(
        db,
        ticket_id=ticket.id,
        model=result.model,
        predicted_team=result.team,
        confidence=result.confidence,
        latency_ms=result.latency_ms,
        cost_usd=result.cost_usd,
        probabilities=evidence,
    )
    return result


@router.post("/route/preview", response_model=RouteResponse)
async def route_preview(
    payload: RouteRequest,
    user: CurrentUser,
    db: DbSession,
) -> RouteResponse:
    """Classify without persisting — the routing spike, now authenticated.

    Uses the org's taxonomy when available; falls back to DEFAULT_TEAMS.
    """
    org_teams_list = await teams_repo.list_teams(db, org_id=user.org_id, include_inactive=False)
    org_taxonomy: dict[str, str] | None = None
    if org_teams_list:
        org_taxonomy = {t.name: (t.description or t.name) for t in org_teams_list}

    return await route_ticket(payload, teams=org_taxonomy)
