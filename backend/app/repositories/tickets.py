"""Ticket + message queries — always org-scoped."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, func, or_, select, update
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.domain.models import (
    Feedback,
    RoutingDecision,
    Suggestion,
    Team,
    Ticket,
    TicketMessage,
)
from app.services.policy import TicketScope

# Statuses that stamp / clear `resolved_at`.
RESOLVED_STATUSES = frozenset({"resolved", "closed"})
EDITABLE_FIELDS = frozenset({"status", "priority", "team_id", "assignee_id"})


def visibility_filters(scope: TicketScope) -> list[ColumnElement[bool]]:
    """SQL mirror of `policy.can_view_ticket` for an internal viewer (plan §4.4).

    Both halves of the rule live here so the ORM columns are named once:
    ``department_id IS NULL`` (org-wide) or ``department_id IN scope``, *or* the
    viewer is the assignee. Assignment grants visibility, never knowledge — the
    knowledge boundary is `RetrievalScope`, applied in `kb.py`.

    Requesters must **not** be given a scope: their narrowing is `requester_id`,
    and adding a department filter would wrongly hide their own tickets.
    """
    if scope.all_departments:
        return []
    in_scope = or_(
        Ticket.department_id.is_(None),
        Ticket.department_id.in_(sorted(scope.department_ids)),
    )
    if scope.viewer_id is None:
        return [in_scope]
    return [or_(in_scope, Ticket.assignee_id == scope.viewer_id)]



def _team_name_subquery() -> Any:
    return (
        select(Team.name)
        .where(Team.id == Ticket.team_id, Team.org_id == Ticket.org_id)
        .limit(1)
        .scalar_subquery()
    )


def _latest_confidence_subquery() -> Any:
    return (
        select(RoutingDecision.confidence)
        .where(RoutingDecision.ticket_id == Ticket.id)
        .order_by(RoutingDecision.created_at.desc())
        .limit(1)
        .scalar_subquery()
    )


async def create_ticket(
    session: AsyncSession,
    *,
    org_id: UUID,
    requester_id: UUID | None,
    subject: str,
    body: str,
    channel: str = "web",
    priority: str | None = None,
) -> Ticket:
    ticket = Ticket(
        org_id=org_id,
        requester_id=requester_id,
        subject=subject,
        body=body,
        channel=channel,
        priority=priority,
    )
    session.add(ticket)
    await session.flush()
    return ticket


async def get_ticket(
    session: AsyncSession,
    *,
    org_id: UUID,
    ticket_id: UUID,
    requester_id: UUID | None = None,
    scope: TicketScope | None = None,
    include_embedding: bool = False,
) -> Ticket | None:
    """Org-scoped fetch; `requester_id` narrows it for requesters, `scope` for agents.

    Passing neither returns any ticket in the org (internal callers only). An
    out-of-scope id comes back as `None`, which the routes map to **404**, never 403
    (plan §4.4: out-of-scope id → 404).

    The vector column is deferred on the model; only related-ticket search needs it.
    """
    statement = select(Ticket).where(Ticket.org_id == org_id, Ticket.id == ticket_id)
    if include_embedding:
        statement = statement.options(undefer(Ticket.embedding))
    if requester_id is not None:
        statement = statement.where(Ticket.requester_id == requester_id)
    if scope is not None:
        statement = statement.where(*visibility_filters(scope))
    return await session.scalar(statement)


def _latest_decision_band_subquery() -> Any:
    """Return the ``decision`` band stored in the latest routing_decisions row."""
    return (
        select(RoutingDecision.probabilities["decision"].astext)
        .where(RoutingDecision.ticket_id == Ticket.id)
        .order_by(RoutingDecision.created_at.desc())
        .limit(1)
        .scalar_subquery()
    )


async def list_tickets(
    session: AsyncSession,
    *,
    org_id: UUID,
    requester_id: UUID | None = None,
    status: str | None = None,
    team_id: UUID | None = None,
    assignee_id: UUID | None = None,
    unassigned: bool | None = None,
    needs_review: bool | None = None,
    scope: TicketScope | None = None,
    limit: int = 50,
) -> list[tuple[Ticket, str | None, float | None]]:
    """Returns `(ticket, team_name, latest_confidence)` — single round trip.

    ``needs_review=True`` keeps only tickets whose latest routing decision is
    in the ``review`` or ``human`` band.  ``needs_review=False`` keeps only
    tickets in the ``auto`` band.  ``None`` returns all tickets.

    ``scope`` narrows to the caller's departments (plus org-wide rows and their
    own assignments). Requesters pass ``requester_id`` instead — see
    `visibility_filters`.
    """
    statement = (
        select(Ticket, _team_name_subquery(), _latest_confidence_subquery())
        .where(Ticket.org_id == org_id)
        .order_by(Ticket.created_at.desc())
        .limit(limit)
    )
    if requester_id is not None:
        statement = statement.where(Ticket.requester_id == requester_id)
    if scope is not None:
        statement = statement.where(*visibility_filters(scope))
    if status is not None:
        statement = statement.where(Ticket.status == status)
    if team_id is not None:
        statement = statement.where(Ticket.team_id == team_id)
    if assignee_id is not None:
        statement = statement.where(Ticket.assignee_id == assignee_id)
    if unassigned:
        statement = statement.where(Ticket.assignee_id.is_(None))
    if needs_review is not None:
        # Correlated subquery: latest routing decision band stored in probabilities JSONB.
        band_sub = _latest_decision_band_subquery()
        if needs_review:
            statement = statement.where(band_sub.in_(["review", "human"]))
        else:
            statement = statement.where(band_sub == "auto")

    rows = (await session.execute(statement)).all()
    return [(row[0], row[1], row[2]) for row in rows]


@dataclass(frozen=True, slots=True)
class TicketDetailBundle:
    """Everything `TicketDetail` reads alongside the ticket row, in one query."""

    team_name: str | None
    confidence: float | None
    decision: dict[str, Any] | None
    messages: list[dict[str, Any]]
    suggestions: list[dict[str, Any]]
    feedback: list[dict[str, Any]]


def _decode_json(value: Any) -> Any:
    """Normalise JSON aggregates: asyncpg may return text or decoded values."""
    if isinstance(value, (str, bytes, bytearray)):
        return json.loads(value)
    return value


def _json_objects(value: Any) -> list[dict[str, Any]]:
    decoded = _decode_json(value) or []
    return [item for item in decoded if isinstance(item, dict)]


def _ticket_detail_columns(
    *, include_internal: bool, include_feedback: bool
) -> tuple[Any, Any, Any, Any, Any, Any]:
    """Scalar subqueries for the fields alongside a ``tickets`` row.

    All are correlated to the outer ``Ticket`` row, which carries both the
    ticket id and the org boundary for child tables.
    """
    team_name = (
        select(Team.name)
        .where(Team.org_id == Ticket.org_id, Team.id == Ticket.team_id)
        .limit(1)
        .correlate(Ticket)
        .scalar_subquery()
    )
    confidence = (
        select(RoutingDecision.confidence)
        .where(RoutingDecision.ticket_id == Ticket.id)
        .order_by(RoutingDecision.created_at.desc())
        .limit(1)
        .correlate(Ticket)
        .scalar_subquery()
    )
    decision_json = (
        select(
            func.jsonb_build_object(
                "model", RoutingDecision.model,
                "predicted_team", RoutingDecision.predicted_team,
                "confidence", RoutingDecision.confidence,
                "created_at", RoutingDecision.created_at,
            )
        )
        .where(RoutingDecision.ticket_id == Ticket.id)
        .order_by(RoutingDecision.created_at.desc())
        .limit(1)
        .correlate(Ticket)
        .scalar_subquery()
    )

    message_object = func.jsonb_build_object(
        "id", TicketMessage.id,
        "ticket_id", TicketMessage.ticket_id,
        "author_id", TicketMessage.author_id,
        "role", TicketMessage.role,
        "body", TicketMessage.body,
        "is_internal", TicketMessage.is_internal,
        "created_at", TicketMessage.created_at,
    )
    messages_query = (
        select(
            func.coalesce(
                func.jsonb_agg(
                    aggregate_order_by(message_object, TicketMessage.created_at.asc())
                ),
                func.jsonb_build_array(),
            )
        )
        .where(TicketMessage.ticket_id == Ticket.id)
        .correlate(Ticket)
    )
    if not include_internal:
        messages_query = messages_query.where(TicketMessage.is_internal.is_(False))
    messages_json = messages_query.scalar_subquery()

    suggestion_object = func.jsonb_build_object(
        "id", Suggestion.id,
        "status", Suggestion.status,
        "answer", Suggestion.answer,
        "edited_answer", Suggestion.edited_answer,
        "citations", Suggestion.citations,
        "confidence", Suggestion.confidence,
        "groundedness", Suggestion.groundedness,
        "model", Suggestion.model,
        "accepted_by", Suggestion.accepted_by,
        "created_at", Suggestion.created_at,
    )
    suggestions_json = (
        select(
            func.coalesce(
                func.jsonb_agg(
                    aggregate_order_by(suggestion_object, Suggestion.created_at.desc())
                ),
                func.jsonb_build_array(),
            )
        )
        .where(Suggestion.ticket_id == Ticket.id)
        .correlate(Ticket)
        .scalar_subquery()
    )

    feedback_json: Any = func.jsonb_build_array()
    if include_feedback:
        feedback_object = func.jsonb_build_object(
            "id", Feedback.id,
            "ticket_id", Feedback.ticket_id,
            "suggestion_id", Feedback.suggestion_id,
            "actor_id", Feedback.actor_id,
            "action", Feedback.action,
            "reason_code", Feedback.reason_code,
            "comment", Feedback.comment,
            "created_at", Feedback.created_at,
        )
        feedback_json = (
            select(
                func.coalesce(
                    func.jsonb_agg(
                        aggregate_order_by(feedback_object, Feedback.created_at.desc())
                    ),
                    func.jsonb_build_array(),
                )
            )
            .where(Feedback.ticket_id == Ticket.id)
            .correlate(Ticket)
            .scalar_subquery()
        )

    return (
        team_name,
        confidence,
        decision_json,
        messages_json,
        suggestions_json,
        feedback_json,
    )


def _decode_ticket_detail_row(values: Any) -> TicketDetailBundle:
    decision = _decode_json(values[2])
    return TicketDetailBundle(
        team_name=values[0],
        confidence=values[1],
        decision=decision if isinstance(decision, dict) else None,
        messages=_json_objects(values[3]),
        suggestions=_json_objects(values[4]),
        feedback=_json_objects(values[5]),
    )


async def load_ticket_detail(
    session: AsyncSession,
    *,
    org_id: UUID,
    ticket_id: UUID,
    include_internal: bool,
    include_feedback: bool,
) -> TicketDetailBundle:
    """Load the ticket's detail fields once (six sequential reads collapsed).

    The detail screen used to issue six sequential queries after the ticket fetch;
    at remote-Postgres RTTs that dominated load time. These reads are independent
    and return small payloads, so they are aggregated into JSONB columns of one
    statement. The outer ``tickets`` row pins both tenant filters for the
    correlated subqueries.
    """
    columns = _ticket_detail_columns(
        include_internal=include_internal, include_feedback=include_feedback
    )
    row = (
        await session.execute(
            select(*columns).where(Ticket.id == ticket_id, Ticket.org_id == org_id)
        )
    ).one_or_none()
    if row is None:
        return TicketDetailBundle(None, None, None, [], [], [])
    return _decode_ticket_detail_row(row)


async def get_ticket_with_detail(
    session: AsyncSession,
    *,
    org_id: UUID,
    ticket_id: UUID,
    requester_id: UUID | None = None,
    scope: TicketScope | None = None,
    include_internal: bool,
    include_feedback: bool,
) -> tuple[Ticket, TicketDetailBundle] | None:
    """Ticket fetch + detail bundle in one statement (GET /tickets/{id})."""
    columns = _ticket_detail_columns(
        include_internal=include_internal, include_feedback=include_feedback
    )
    statement = (
        select(Ticket, *columns)
        .where(Ticket.org_id == org_id, Ticket.id == ticket_id)
    )
    if requester_id is not None:
        statement = statement.where(Ticket.requester_id == requester_id)
    if scope is not None:
        statement = statement.where(*visibility_filters(scope))
    row = (await session.execute(statement)).first()
    if row is None:
        return None
    return row[0], _decode_ticket_detail_row(row[1:])


async def team_name_for(
    session: AsyncSession,
    *,
    org_id: UUID,
    team_id: UUID | None,
) -> str | None:
    if team_id is None:
        return None
    return await session.scalar(
        select(Team.name).where(Team.org_id == org_id, Team.id == team_id)
    )


async def latest_confidence(
    session: AsyncSession,
    *,
    org_id: UUID,
    ticket_id: UUID,
) -> float | None:
    return await session.scalar(
        select(RoutingDecision.confidence)
        .join(Ticket, Ticket.id == RoutingDecision.ticket_id)
        .where(Ticket.org_id == org_id, Ticket.id == ticket_id)
        .order_by(RoutingDecision.created_at.desc())
        .limit(1)
    )


def apply_update(ticket: Ticket, changes: dict[str, Any]) -> set[str]:
    """Apply a validated patch dict; returns the field names actually touched.

    `None` is meaningful here ("clear the assignee"), so callers must pass only
    explicitly-set fields (`model_dump(exclude_unset=True)`).
    """
    touched = set(changes) & EDITABLE_FIELDS

    if "status" in touched and changes["status"] is not None:
        status = str(changes["status"])
        ticket.status = status
        if status in RESOLVED_STATUSES:
            ticket.resolved_at = datetime.now(UTC)
        else:
            ticket.resolved_at = None
    if "priority" in touched:
        ticket.priority = changes["priority"]
    if "team_id" in touched:
        ticket.team_id = changes["team_id"]
    if "assignee_id" in touched:
        ticket.assignee_id = changes["assignee_id"]
    return touched


# --------------------------------------------------------------------------- #
# messages
# --------------------------------------------------------------------------- #
async def claim_ticket(
    db: AsyncSession, *, org_id: UUID, ticket_id: UUID, user_id: UUID
) -> bool:
    """Assign the ticket to ``user_id`` only if nobody holds it; ``False`` when already taken.

    One conditional UPDATE, so two agents claiming at once cannot both win: Postgres
    re-checks ``assignee_id IS NULL`` after waiting on the first writer's row lock.
    """
    claimed = await db.execute(
        update(Ticket)
        .where(Ticket.id == ticket_id, Ticket.org_id == org_id, Ticket.assignee_id.is_(None))
        .values(assignee_id=user_id)
        .returning(Ticket.id)
    )
    return claimed.scalar_one_or_none() is not None


async def create_message(
    session: AsyncSession,
    *,
    org_id: UUID,
    ticket_id: UUID,
    author_id: UUID | None,
    role: str,
    body: str,
    is_internal: bool = False,
) -> TicketMessage | None:
    """Insert only when the ticket belongs to `org_id`.

    Returns `None` for a cross-org ticket id: a valid author must not be able
    to attach a message to another tenant's ticket.
    """
    owned = await session.scalar(
        select(Ticket.id).where(Ticket.org_id == org_id, Ticket.id == ticket_id)
    )
    if owned is None:
        return None
    message = TicketMessage(
        ticket_id=ticket_id,
        author_id=author_id,
        role=role,
        body=body,
        is_internal=is_internal,
    )
    session.add(message)
    await session.flush()
    return message


async def list_messages(
    session: AsyncSession,
    *,
    org_id: UUID,
    ticket_id: UUID,
    include_internal: bool,
) -> list[TicketMessage]:
    """Joins `tickets` so the org filter applies to the message's parent."""
    statement = (
        select(TicketMessage)
        .join(Ticket, Ticket.id == TicketMessage.ticket_id)
        .where(Ticket.org_id == org_id, TicketMessage.ticket_id == ticket_id)
        .order_by(TicketMessage.created_at)
    )
    if not include_internal:
        statement = statement.where(TicketMessage.is_internal.is_(False))
    return list(await session.scalars(statement))
