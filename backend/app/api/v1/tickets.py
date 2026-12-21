"""Ticket + message endpoints, backed by Postgres (Weeks 1-5).

Every handler derives `org_id` from the session -- never from the request body --
and every repository call is org-scoped. Requesters are additionally filtered
by `requester_id` and never see internal notes.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, DbSession, TicketScopeDep
from app.api.limits import MODEL_SPEND_GUARDS, limit_by_user
from app.api.v1.visibility import requester_scope, visible_ticket
from app.core import rate_limit
from app.core.config import get_settings
from app.domain.models import Ticket as TicketModel
from app.domain.models import User
from app.domain.schemas import (
    EscalateRequest,
    EscalateResponse,
    EscalationRead,
    FeedbackRead,
    MessageCreate,
    MessageRead,
    RelatedTicket,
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
from app.providers.base import GenerationProvider, ProviderUnavailableError
from app.providers.registry import get_generation_provider
from app.repositories import escalations as escalations_repo
from app.repositories import suggestions as suggestions_repo
from app.repositories import teams as teams_repo
from app.repositories import tickets as tickets_repo
from app.repositories import users as users_repo
from app.services import auto_triage
from app.services.answering import get_generation_provider as org_generation_provider
from app.services.dedupe import related_tickets as find_related
from app.services.permissions import (
    REQUESTER,
    can_read_internal_notes,
    can_route,
    can_set_status,
    can_update_ticket,
    can_write_internal_note,
)
from app.services.routing import route_ticket

logger = logging.getLogger(__name__)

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


def _ticket_detail(
    ticket: TicketModel, bundle: tickets_repo.TicketDetailBundle
) -> TicketDetail:
    return TicketDetail(
        **_ticket_read(ticket, bundle.team_name, bundle.confidence).model_dump(),
        priority=TicketPriority(ticket.priority) if ticket.priority else None,
        requester_id=ticket.requester_id,
        assignee_id=ticket.assignee_id,
        team_id=ticket.team_id,
        department_id=ticket.department_id,
        language=ticket.language,
        resolved_at=ticket.resolved_at,
        messages=[MessageRead.model_validate(message) for message in bundle.messages],
        routing=(
            RoutingInfo.model_validate(bundle.decision)
            if bundle.decision is not None
            else None
        ),
        suggestions=[
            SuggestionRead.model_validate(suggestion) for suggestion in bundle.suggestions
        ],
        feedback=[FeedbackRead.model_validate(item) for item in bundle.feedback],
    )


async def _detail(db: AsyncSession, user: User, ticket: TicketModel) -> TicketDetail:
    bundle = await tickets_repo.load_ticket_detail(
        db,
        org_id=user.org_id,
        ticket_id=ticket.id,
        include_internal=can_read_internal_notes(user.role),
        include_feedback=user.role != REQUESTER,
    )
    return _ticket_detail(ticket, bundle)


# --------------------------------------------------------------------------- #
# CRUD
# --------------------------------------------------------------------------- #
@router.post(
    "/tickets",
    response_model=TicketDetail,
    status_code=status.HTTP_201_CREATED,
    # Each new ticket can start auto-triage, which calls models.
    dependencies=[Depends(limit_by_user(rate_limit.ticket_create))],
)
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
    if await auto_triage.is_enabled(db, user.org_id):
        # Queued for the worker (or run in-process); it waits for our commit and never raises.
        await auto_triage.dispatch(user.org_id, ticket.id)
    return await _detail(db, user, ticket)


@router.get("/tickets", response_model=list[Ticket])
async def list_tickets(
    user: CurrentUser,
    db: DbSession,
    scope: TicketScopeDep,
    status: TicketStatus | None = None,
    team_id: UUID | None = None,
    assignee_id: UUID | None = None,
    unassigned: bool | None = Query(default=None),
    needs_review: bool | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[Ticket]:
    requester_id, department_scope = requester_scope(user, scope)
    rows = await tickets_repo.list_tickets(
        db,
        org_id=user.org_id,
        requester_id=requester_id,
        status=status.value if status is not None else None,
        team_id=team_id,
        assignee_id=assignee_id,
        unassigned=unassigned,
        needs_review=needs_review,
        scope=department_scope,
        limit=limit,
    )
    return [_ticket_read(ticket, team_name, confidence) for ticket, team_name, confidence in rows]


@router.get("/tickets/{ticket_id}", response_model=TicketDetail)
async def get_ticket(
    ticket_id: UUID, user: CurrentUser, db: DbSession, scope: TicketScopeDep
) -> TicketDetail:
    requester_id, department_scope = requester_scope(user, scope)
    loaded = await tickets_repo.get_ticket_with_detail(
        db,
        org_id=user.org_id,
        ticket_id=ticket_id,
        requester_id=requester_id,
        scope=department_scope,
        include_internal=can_read_internal_notes(user.role),
        include_feedback=user.role != REQUESTER,
    )
    if loaded is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    ticket, bundle = loaded
    return _ticket_detail(ticket, bundle)


@router.patch("/tickets/{ticket_id}", response_model=TicketDetail)
async def update_ticket(
    ticket_id: UUID,
    payload: TicketPatch,
    user: CurrentUser,
    db: DbSession,
    scope: TicketScopeDep,
) -> TicketDetail:
    ticket = await visible_ticket(db, user, ticket_id, scope)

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

    new_team = None
    if changes.get("team_id") is not None:
        new_team = await teams_repo.get_team(
            db, org_id=user.org_id, team_id=changes["team_id"]
        )
        if new_team is None:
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
    if "team_id" in changes:
        # The ticket's department follows its team (plan §6): a manually routed
        # ticket lands in the team's department, and clearing the team makes it
        # org-wide again. Set here, not via `changes`, so a client can never
        # patch department_id independently of the team.
        ticket.department_id = new_team.department_id if new_team is not None else None
    await db.flush()
    return await _detail(db, user, ticket)


@router.post("/tickets/{ticket_id}/claim", response_model=TicketDetail)
async def claim_ticket(
    ticket_id: UUID,
    user: CurrentUser,
    db: DbSession,
    scope: TicketScopeDep,
) -> TicketDetail:
    """Take an unassigned ticket. 409 when another agent already holds it.

    Unlike ``PATCH assignee_id`` (an explicit reassignment) this never overwrites: the claim
    is a single conditional UPDATE, so concurrent claims have exactly one winner.
    """
    if not can_update_ticket(role=user.role, fields={"assignee_id"}):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only agents and owners can claim tickets"
        )
    ticket = await visible_ticket(db, user, ticket_id, scope)
    if ticket.assignee_id != user.id:  # claiming your own ticket again is a no-op, not a conflict
        claimed = await tickets_repo.claim_ticket(
            db, org_id=user.org_id, ticket_id=ticket.id, user_id=user.id
        )
        if not claimed:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This ticket was just taken by another agent.",
            )
        await db.refresh(ticket)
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
    scope: TicketScopeDep,
) -> MessageRead:
    if payload.is_internal and not can_write_internal_note(user.role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only agents and owners can write internal notes",
        )

    ticket = await visible_ticket(db, user, ticket_id, scope)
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
@router.post(
    "/tickets/{ticket_id}/route", response_model=RouteResponse, dependencies=MODEL_SPEND_GUARDS
)
async def route_existing_ticket(
    ticket_id: UUID,
    user: CurrentUser,
    db: DbSession,
    scope: TicketScopeDep,
) -> RouteResponse:
    if not can_route(user.role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only agents and owners can route"
        )

    ticket = await visible_ticket(db, user, ticket_id, scope)

    return await auto_triage.route_and_assign(db, org_id=user.org_id, ticket=ticket)


@router.post("/route/preview", response_model=RouteResponse, dependencies=MODEL_SPEND_GUARDS)
async def route_preview(
    payload: RouteRequest,
    user: CurrentUser,
    db: DbSession,
) -> RouteResponse:
    """Classify without persisting -- the routing spike, now authenticated.

    Uses the org's taxonomy when available; falls back to DEFAULT_TEAMS.
    """
    org_teams_list = await teams_repo.list_teams(db, org_id=user.org_id, include_inactive=False)
    org_taxonomy: dict[str, str] | None = None
    if org_teams_list:
        org_taxonomy = {t.name: (t.description or t.name) for t in org_teams_list}

    return await route_ticket(payload, teams=org_taxonomy, db=db, org_id=user.org_id)


# --------------------------------------------------------------------------- #
# Week 5: related tickets
# --------------------------------------------------------------------------- #

_AGENT_ROLES = frozenset({"owner", "agent"})


@router.get(
    "/tickets/{ticket_id}/related",
    response_model=list[RelatedTicket],
    dependencies=MODEL_SPEND_GUARDS,
)
async def get_related_tickets(
    ticket_id: UUID,
    user: CurrentUser,
    db: DbSession,
    scope: TicketScopeDep,
    limit: int = Query(default=5, ge=1, le=20),
    status_filter: str = Query(default="all", alias="status"),
) -> list[RelatedTicket]:
    """Return duplicate/related tickets for a ticket.

    Requires owner or agent role; requesters receive 403.
    Cross-org tickets return 404 (never 403 -- avoids UUID enumeration).
    Candidate tickets are narrowed to the caller's departments, so a duplicate
    outside their scope is never revealed (plan §4.4).

    ``status=all`` searches both open and resolved tickets.
    ``status=open`` restricts to open tickets only.
    ``status=resolved`` restricts to resolved tickets only.
    """
    if user.role not in _AGENT_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only agents and owners can view related tickets",
        )

    ticket = await visible_ticket(
        db, user, ticket_id, scope, include_embedding=True
    )

    if status_filter == "open":
        statuses: tuple[str, ...] = ("open", "new", "pending")
    elif status_filter == "resolved":
        statuses = ("resolved", "closed")
    else:
        statuses = ("open", "new", "pending", "resolved", "closed")

    return await find_related(
        db,
        org_id=user.org_id,
        ticket=ticket,
        statuses=statuses,
        limit=limit,
        scope=scope,
    )


# --------------------------------------------------------------------------- #
# Week 5: escalation
# --------------------------------------------------------------------------- #

_ESCALATE_PROMPT_TEMPLATE = (
    "You are summarizing a support ticket for handoff to a human agent. "
    "Be concise, factual, and do not invent details not present below.\n\n"
    "TICKET SUBJECT: {subject}\n\n"
    "TICKET BODY: {body}\n\n"
    "ESCALATION REASON: {reason}\n\n"
    "{note_section}"
    "{suggestion_section}"
    "Write a short handoff summary (3-5 sentences) covering:\n"
    "1. What the customer needs.\n"
    "2. What was attempted (if any AI suggestion was generated).\n"
    "3. Why it is being escalated.\n"
    "4. A suggested next step for the human agent."
)

_FALLBACK_SUMMARY = (
    "This ticket has been escalated for human review. "
    "Please examine the ticket history and assist the customer directly."
)


class _NoModel:
    """Stands in when the org's generation binding is broken: always fails, so the caller
    uses its deterministic template."""

    async def answer(self, **_: object) -> object:
        raise ProviderUnavailableError("the generation model is not available")


async def _build_escalation_summary(
    ticket: TicketModel,
    reason: str,
    note: str | None,
    latest_suggestion_status: str | None,
    latest_groundedness: float | None,
    provider: GenerationProvider | None = None,
) -> str:
    """Generate a handoff summary using the generation provider.

    Returns the generated summary, or a deterministic fallback on failure.
    Never raises.
    """
    note_section = f"AGENT NOTE: {note}\n\n" if note else ""
    if latest_suggestion_status is not None:
        g_str = f"{latest_groundedness:.2f}" if latest_groundedness is not None else "N/A"
        suggestion_section = (
            f"LAST AI SUGGESTION: status={latest_suggestion_status}, "
            f"groundedness={g_str}\n\n"
        )
    else:
        suggestion_section = "LAST AI SUGGESTION: none generated yet\n\n"

    prompt = _ESCALATE_PROMPT_TEMPLATE.format(
        subject=ticket.subject,
        body=ticket.body[:2000],
        reason=reason,
        note_section=note_section,
        suggestion_section=suggestion_section,
    )

    try:
        gen_provider = provider if provider is not None else get_generation_provider()
        result = await gen_provider.answer(question=prompt, context_chunks=[])
        if result.answer and result.answer.strip():
            return result.answer.strip()
    except Exception as exc:
        logger.warning("escalation: summary generation failed (%s); using fallback", exc)

    return _FALLBACK_SUMMARY


@router.post(
    "/tickets/{ticket_id}/escalate",
    response_model=EscalateResponse,
    status_code=status.HTTP_201_CREATED,
    # No budget gate: escalating a ticket must still work with the template summary.
    dependencies=[Depends(limit_by_user(rate_limit.model_calls))],
)
async def escalate_ticket(
    ticket_id: UUID,
    payload: EscalateRequest,
    user: CurrentUser,
    db: DbSession,
    scope: TicketScopeDep,
) -> EscalateResponse:
    """Escalate a ticket to a human agent.

    Requires owner or agent role. Requesters receive 403.
    Cross-org tickets return 404.

    - Generates a handoff summary (falls back gracefully on provider error).
    - Persists the summary as an internal TicketMessage (not visible to requesters).
    - Inserts the escalation row.
    - Sets ticket.status = "escalated".
    """
    if user.role not in _AGENT_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only agents and owners can escalate tickets",
        )

    ticket = await visible_ticket(db, user, ticket_id, scope)

    # Look up the latest suggestion for context in the summary.
    suggestion_rows = await suggestions_repo.list_for_ticket(
        db, org_id=user.org_id, ticket_id=ticket.id
    )
    latest_sugg_status: str | None = None
    latest_groundedness: float | None = None
    if suggestion_rows:
        latest = suggestion_rows[0]  # newest first
        latest_sugg_status = latest.status
        latest_groundedness = latest.groundedness

    # Look up latest routing confidence for the escalation row.
    confidence = await tickets_repo.latest_confidence(
        db, org_id=user.org_id, ticket_id=ticket.id
    )

    # The org's configured generation model writes the summary. When it is broken the plain
    # template is used; this never reaches for the .env provider instead.
    try:
        summary_provider: GenerationProvider = await org_generation_provider(db, user.org_id)
    except ProviderUnavailableError:
        summary_provider = _NoModel()

    # Generate (or fall back to) the handoff summary. Never raises.
    summary = await _build_escalation_summary(
        ticket,
        reason=payload.reason.value,
        note=payload.note,
        latest_suggestion_status=latest_sugg_status,
        latest_groundedness=latest_groundedness,
        provider=summary_provider,
    )

    # Persist the summary as an internal message so agents see it but requesters don't.
    await tickets_repo.create_message(
        db,
        org_id=user.org_id,
        ticket_id=ticket.id,
        author_id=user.id,
        role=user.role,
        body=summary,
        is_internal=True,
    )

    # Compute SLA due date.
    settings = get_settings()
    sla_due_at = datetime.now(UTC) + timedelta(hours=settings.escalation_sla_hours)

    # Insert escalation row.
    escalation = await escalations_repo.create_escalation(
        db,
        org_id=user.org_id,
        ticket_id=ticket.id,
        reason=payload.reason.value,
        confidence=confidence,
        assigned_to=ticket.assignee_id,
        sla_due_at=sla_due_at,
    )

    # Update ticket status.
    ticket.status = "escalated"
    await db.flush()

    return EscalateResponse(
        escalation=EscalationRead(
            id=escalation.id,
            ticket_id=escalation.ticket_id,
            org_id=escalation.org_id,
            reason=escalation.reason,
            confidence=escalation.confidence,
            assigned_to=escalation.assigned_to,
            sla_due_at=escalation.sla_due_at,
            created_at=escalation.created_at,
        ),
        summary=summary,
    )


@router.get(
    "/tickets/{ticket_id}/escalation",
    response_model=EscalationRead,
)
async def get_ticket_escalation(
    ticket_id: UUID,
    user: CurrentUser,
    db: DbSession,
    scope: TicketScopeDep,
) -> EscalationRead:
    """Latest escalation row for a ticket (owner/agent only).

    Powers the human-resolution queue: reason, routing confidence captured at
    handoff, SLA due time, and assignee. The handoff summary itself is an
    internal ticket message and ships with the ticket detail.
    """
    if user.role not in _AGENT_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only agents and owners can view escalations",
        )

    ticket = await visible_ticket(db, user, ticket_id, scope)

    escalation = await escalations_repo.get_latest_escalation(
        db, org_id=user.org_id, ticket_id=ticket.id
    )
    if escalation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="No escalation for this ticket"
        )

    return EscalationRead(
        id=escalation.id,
        ticket_id=escalation.ticket_id,
        org_id=escalation.org_id,
        reason=escalation.reason,
        confidence=escalation.confidence,
        assigned_to=escalation.assigned_to,
        sla_due_at=escalation.sla_due_at,
        created_at=escalation.created_at,
    )
