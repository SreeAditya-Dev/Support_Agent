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
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.db import get_sessionmaker, scope_to_org
from app.core.queue import enqueue_triage
from app.domain.models import Organization, Ticket
from app.domain.schemas import RouteRequest, RouteResponse
from app.repositories import model_calls as mc_repo
from app.repositories import routing as routing_repo
from app.repositories import teams as teams_repo
from app.repositories import tickets as tickets_repo
from app.services.answering import _safe_suggest
from app.services.budget import BudgetExceededError, BudgetService
from app.services.policy import RetrievalScope
from app.services.routing import route_ticket

logger = logging.getLogger(__name__)

ROUTING_KEY = "auto_routing"
DRAFT_KEY = "auto_draft"
LEGACY_KEY = "auto_triage"

# FastAPI runs background tasks before the request's session commits, so the new ticket is
# not visible yet when the task starts. Wait for the commit instead of giving up.
_COMMIT_WAIT_ATTEMPTS = 20
_COMMIT_WAIT_SECONDS = 0.5

# Outcomes of the two stages.
ALREADY_TRIAGED = "already_triaged"
HUMAN_QUEUE = "human_queue"  # routed, but not confident enough to assign
ROUTED = "routed"  # team (and department) assigned
DRAFTED = "drafted"  # a grounded draft is waiting for the agent
NO_DRAFT = "no_draft"  # the knowledge base could not support an answer; agent writes it


@dataclass(frozen=True, slots=True)
class TriageFlags:
    """Two owner switches: who does the routing, and who writes the draft."""

    routing: bool = False  # Decision picks the team and department on create
    draft: bool = False  # the knowledge base drafts a reply on create

    @property
    def any(self) -> bool:
        return self.routing or self.draft


def _flags_from(settings: dict[str, object]) -> TriageFlags:
    if ROUTING_KEY in settings or DRAFT_KEY in settings:
        return TriageFlags(bool(settings.get(ROUTING_KEY)), bool(settings.get(DRAFT_KEY)))
    # Before the split there was one switch; "on" meant both steps.
    legacy = bool(settings.get(LEGACY_KEY))
    return TriageFlags(legacy, legacy)


async def read_flags(db: AsyncSession, org_id: UUID) -> TriageFlags:
    settings = (
        await db.execute(select(Organization.settings).where(Organization.id == org_id))
    ).scalar_one_or_none()
    return _flags_from(settings or {})


async def is_enabled(db: AsyncSession, org_id: UUID) -> bool:
    return (await read_flags(db, org_id)).any


async def write_flags(db: AsyncSession, org_id: UUID, flags: TriageFlags) -> TriageFlags | None:
    """Persist both switches. Returns the previous values, or ``None`` for an unknown org."""
    org = await db.get(Organization, org_id)
    if org is None:
        return None
    settings = dict(org.settings or {})
    previous = _flags_from(settings)
    settings.pop(LEGACY_KEY, None)
    settings[ROUTING_KEY] = flags.routing
    settings[DRAFT_KEY] = flags.draft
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
    """Stage 2: a knowledge draft for the agent, or no draft when nothing supports one."""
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
    return NO_DRAFT if suggestion.status == "escalated" else DRAFTED


async def _load_ticket(db: AsyncSession, org_id: UUID, ticket_id: UUID) -> Ticket | None:
    await scope_to_org(db, org_id)  # RLS: transaction-local, so re-applied per session
    return await db.scalar(
        select(Ticket).where(Ticket.id == ticket_id, Ticket.org_id == org_id)
    )


_running: set[asyncio.Task[None]] = set()


async def dispatch(org_id: UUID, ticket_id: UUID) -> None:
    """Hand a new ticket to the Arq worker, or run it in this process when none can take it.

    The queue survives restarts and caps concurrency; the in-process run is the fallback for
    development, an unreachable Redis, or no live worker (see ``app.core.queue``).
    """
    if not await enqueue_triage(org_id, ticket_id):
        schedule_inline(org_id, ticket_id)


def schedule_inline(org_id: UUID, ticket_id: UUID) -> None:
    """Start the pipeline for a new ticket in this process, without tying it to the request.

    FastAPI's BackgroundTasks run *before* the request's session commits, and the task waits
    for that commit, so the commit stalled for the whole wait and the run gave up. A free
    task lets the request commit at once; ``run_in_background`` then finds the ticket.
    """
    task = asyncio.get_running_loop().create_task(run_in_background(org_id, ticket_id))
    _running.add(task)  # the loop only keeps weak references to tasks
    task.add_done_callback(_running.discard)


async def run_in_background(org_id: UUID, ticket_id: UUID) -> None:
    """Run the enabled steps for a freshly created ticket. Never raises.

    Ticket creation has already committed by the time this runs, and a failure here only
    leaves the ticket for an agent to handle by hand.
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
            flags = await read_flags(db, org_id)
            if not flags.any:
                logger.info("auto-triage: switched off before ticket %s ran; skipped", ticket_id)
                return
            try:
                await BudgetService(db).check_budget(org_id, enforce=True)
            except BudgetExceededError:
                logger.warning("auto-triage: budget spent; ticket %s left for an agent", ticket_id)
                return
            if flags.routing:
                stage = await triage_route(db, org_id=org_id, ticket=ticket)
                await db.commit()
                # A draft needs a confident team; otherwise the agent routes and drafts by hand.
                if not flags.draft or not stage.needs_answer:
                    logger.info("auto-triage: ticket %s -> %s", ticket_id, stage.outcome)
                    return
        # Only reached when the draft switch is on (routing done, or routing left to agents).
        async with get_sessionmaker()() as db:
            ticket = await _load_ticket(db, org_id, ticket_id)
            if ticket is None:
                return
            outcome = await triage_answer(db, org_id=org_id, ticket=ticket)
            await db.commit()
        logger.info("auto-triage: ticket %s -> %s", ticket_id, outcome)
    except Exception:
        logger.exception("auto-triage failed for ticket %s; left for an agent", ticket_id)
