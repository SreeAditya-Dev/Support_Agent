"""Auto-triage: the owner's switch that runs the ticket pipeline on creation.

ON  -> Decision picks the team (and so the department) -> knowledge retrieval and a
       cited, groundedness-gated draft for the agent -> escalate to a human when the
       knowledge base cannot support an answer.
OFF -> nothing runs on create; agents pick tickets up directly.

The switch lives in ``organizations.settings["auto_triage"]`` (no migration). The work
is split in two so that a failed answer step (``_safe_suggest`` rolls back) can never
undo an already-recorded routing decision: ``triage_route`` and ``triage_answer`` are
committed separately by ``run_in_background``.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import get_settings
from app.core.db import get_sessionmaker, scope_to_org
from app.domain.models import Organization, Ticket
from app.domain.schemas import RouteRequest, RouteResponse
from app.repositories import escalations as escalations_repo
from app.repositories import model_calls as mc_repo
from app.repositories import routing as routing_repo
from app.repositories import teams as teams_repo
from app.repositories import tickets as tickets_repo
from app.services.answering import _safe_suggest
from app.services.policy import RetrievalScope
from app.services.routing import route_ticket

logger = logging.getLogger(__name__)

AUTO_TRIAGE_KEY = "auto_triage"

# FastAPI runs background tasks before the request's session commits, so the new ticket is
# not visible yet when the task starts. Wait for the commit instead of giving up.
_COMMIT_WAIT_ATTEMPTS = 20
_COMMIT_WAIT_SECONDS = 0.5

# Outcomes of the two stages.
ALREADY_TRIAGED = "already_triaged"
HUMAN_QUEUE = "human_queue"  # routed, but not confident enough to assign
ROUTED = "routed"  # team (and department) assigned
DRAFTED = "drafted"  # a grounded draft is waiting for the agent
ESCALATED = "escalated"  # no supported answer; handed to a human


async def is_enabled(db: AsyncSession, org_id: UUID) -> bool:
    settings = (
        await db.execute(select(Organization.settings).where(Organization.id == org_id))
    ).scalar_one_or_none()
    return bool((settings or {}).get(AUTO_TRIAGE_KEY, False))


async def set_enabled(db: AsyncSession, org_id: UUID, enabled: bool) -> bool | None:
    """Persist the switch. Returns the previous value, or ``None`` for an unknown org."""
    org = await db.get(Organization, org_id)
    if org is None:
        return None
    settings = dict(org.settings or {})
    previous = bool(settings.get(AUTO_TRIAGE_KEY, False))
    settings[AUTO_TRIAGE_KEY] = enabled
    org.settings = settings
    flag_modified(org, "settings")  # JSONB is not change-tracked on reassignment alone
    await db.flush()
    return previous


async def route_and_assign(db: AsyncSession, *, org_id: UUID, ticket: Ticket) -> RouteResponse:
    """Route one ticket with the Decision model and apply the result.

    Shared by ``POST /tickets/{id}/route`` and auto-triage so both behave identically:
    ``auto``/``review`` bands set the team and its department, ``human`` assigns nothing.
    """
    org_teams = await teams_repo.list_teams(db, org_id=org_id, include_inactive=False)
    taxonomy = {t.name: (t.description or t.name) for t in org_teams} if org_teams else None

    result = await route_ticket(
        RouteRequest(subject=ticket.subject, body=ticket.body),
        teams=taxonomy,
        db=db,
        org_id=org_id,
    )

    evidence: dict[str, object] = {
        **result.probabilities,
        "in_scope": result.in_scope,
        "severity": result.severity,
        "churn_risk": result.churn_risk,
        "margin": result.margin,
        "decision": result.decision,
        "fallback_stage": result.fallback_stage,
        "injection_suspected": result.injection_suspected,
    }

    if result.decision in ("auto", "review"):
        team = await teams_repo.get_team_by_name(db, org_id=org_id, name=result.team)
        if team is not None:
            ticket.team_id = team.id
            # The department follows the routed team (plan §6); no department = org-wide.
            ticket.department_id = team.department_id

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

    provider = (
        "gemini"
        if "gemini" in result.model.lower()
        else ("fake" if "fake" in result.model.lower() else result.model.split(":")[0])
    )
    await mc_repo.record(
        db,
        org_id=org_id,
        ticket_id=ticket.id,
        purpose="routing",
        provider=provider,
        model=result.model,
        input_tokens=0,  # the Decision API reports no input tokens on this path
        output_tokens=0,
        cost_usd=result.cost_usd,
        latency_ms=result.latency_ms,
    )
    return result


@dataclass(slots=True)
class RouteStage:
    outcome: str
    decision: str | None = None

    @property
    def needs_answer(self) -> bool:
        return self.outcome == ROUTED


async def triage_route(db: AsyncSession, *, org_id: UUID, ticket: Ticket) -> RouteStage:
    """Stage 1: Decision routing. Idempotent: a ticket that already has a decision is skipped."""
    if await routing_repo.latest_for_ticket(db, org_id=org_id, ticket_id=ticket.id):
        return RouteStage(ALREADY_TRIAGED)
    result = await route_and_assign(db, org_id=org_id, ticket=ticket)
    if result.decision == "human":
        return RouteStage(HUMAN_QUEUE, result.decision)
    return RouteStage(ROUTED, result.decision)


def draft_scope(ticket: Ticket) -> RetrievalScope:
    """Knowledge a system draft may cite: org-wide documents plus the ticket's own department.

    The draft is stored and shown to every agent who can open the ticket, so it must not
    carry citations from departments the ticket does not belong to (an agent limited to
    other departments could otherwise read them). Restricted documents are never used.
    A ticket with no department sees only org-wide documents.
    """
    department = ticket.department_id
    return RetrievalScope(
        all_departments=False,
        department_ids=frozenset({department}) if department else frozenset(),
        allow_restricted=False,
    )


async def triage_answer(db: AsyncSession, *, org_id: UUID, ticket: Ticket) -> str:
    """Stage 2: knowledge answer for the agent, or escalation when nothing supports one."""
    messages = await tickets_repo.list_messages(
        db, org_id=org_id, ticket_id=ticket.id, include_internal=False
    )
    suggestion = await _safe_suggest(
        db,
        ticket=ticket,
        recent_messages=messages,
        org_id=org_id,
        scope=draft_scope(ticket),
        requested_by=None,  # not an agent's request, so it never counts against their daily cap
    )
    if suggestion.status != "escalated":
        return DRAFTED
    await _escalate(db, org_id=org_id, ticket=ticket)
    return ESCALATED


async def _escalate(db: AsyncSession, *, org_id: UUID, ticket: Ticket) -> None:
    # `_safe_suggest` rolls the session back when the answer step fails, which expires the
    # ORM instance; touching an expired attribute in async code raises MissingGreenlet.
    await db.refresh(ticket)
    confidence = await tickets_repo.latest_confidence(db, org_id=org_id, ticket_id=ticket.id)
    summary = (
        "Auto-triage: no answer supported by the knowledge base could be produced "
        "(no matching knowledge, or the answer model was unavailable), so this ticket "
        f"needs a human.\nSubject: {ticket.subject}"
    )
    if confidence is not None:
        summary += f"\nRouting confidence: {confidence:.2f}"
    # Role "agent" with no author: MessageRead only knows owner/agent/requester, and an
    # internal note is never shown to the requester.
    await tickets_repo.create_message(
        db,
        org_id=org_id,
        ticket_id=ticket.id,
        author_id=None,
        role="agent",
        body=summary,
        is_internal=True,
    )
    await escalations_repo.create_escalation(
        db,
        org_id=org_id,
        ticket_id=ticket.id,
        reason="insufficient_context",
        confidence=confidence,
        assigned_to=ticket.assignee_id,
        sla_due_at=datetime.now(UTC) + timedelta(hours=get_settings().escalation_sla_hours),
    )
    ticket.status = "escalated"
    await db.flush()


async def _load_ticket(db: AsyncSession, org_id: UUID, ticket_id: UUID) -> Ticket | None:
    await scope_to_org(db, org_id)  # RLS: transaction-local, so re-applied per session
    return await db.scalar(
        select(Ticket).where(Ticket.id == ticket_id, Ticket.org_id == org_id)
    )


async def run_in_background(org_id: UUID, ticket_id: UUID) -> None:
    """Run the pipeline for a freshly created ticket. Never raises.

    Ticket creation has already committed by the time this runs, and a failure here only
    leaves the ticket unrouted for an agent to handle by hand.
    """
    try:
        async with get_sessionmaker()() as db:
            ticket = None
            for _ in range(_COMMIT_WAIT_ATTEMPTS):
                ticket = await _load_ticket(db, org_id, ticket_id)
                if ticket is not None:
                    break
                await asyncio.sleep(_COMMIT_WAIT_SECONDS)
            if ticket is None:
                logger.warning("auto-triage: ticket %s never became visible; skipped", ticket_id)
                return
            if not await is_enabled(db, org_id):
                logger.info("auto-triage: switched off before ticket %s ran; skipped", ticket_id)
                return
            stage = await triage_route(db, org_id=org_id, ticket=ticket)
            await db.commit()
        if not stage.needs_answer:
            logger.info("auto-triage: ticket %s -> %s", ticket_id, stage.outcome)
            return
        async with get_sessionmaker()() as db:
            ticket = await _load_ticket(db, org_id, ticket_id)
            if ticket is None:
                return
            outcome = await triage_answer(db, org_id=org_id, ticket=ticket)
            await db.commit()
        logger.info("auto-triage: ticket %s -> %s", ticket_id, outcome)
    except Exception:
        logger.exception("auto-triage failed for ticket %s; left for an agent", ticket_id)
