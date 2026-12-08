"""Ticket endpoints — in-memory store until Postgres/Alembic land (Week 1)."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException, status

from app.domain.schemas import (
    RouteRequest,
    RouteResponse,
    Ticket,
    TicketCreate,
    TicketStatus,
)
from app.services.routing import route_ticket

router = APIRouter(tags=["tickets"])

_TICKETS: dict[UUID, Ticket] = {}


@router.post("/tickets", response_model=Ticket, status_code=status.HTTP_201_CREATED)
async def create_ticket(payload: TicketCreate) -> Ticket:
    ticket = Ticket(subject=payload.subject, body=payload.body, channel=payload.channel)
    _TICKETS[ticket.id] = ticket
    return ticket


@router.get("/tickets", response_model=list[Ticket])
async def list_tickets(
    status_filter: TicketStatus | None = None,
    limit: int = 50,
) -> list[Ticket]:
    items = list(_TICKETS.values())
    if status_filter is not None:
        items = [t for t in items if t.status == status_filter]
    return items[:limit]


@router.get("/tickets/{ticket_id}", response_model=Ticket)
async def get_ticket(ticket_id: UUID) -> Ticket:
    ticket = _TICKETS.get(ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    return ticket


@router.post("/tickets/{ticket_id}/route", response_model=RouteResponse)
async def route_existing_ticket(ticket_id: UUID) -> RouteResponse:
    ticket = _TICKETS.get(ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")

    result = await route_ticket(RouteRequest(subject=ticket.subject, body=ticket.body))
    ticket.team = result.team
    ticket.confidence = result.confidence
    return result


@router.post("/route/preview", response_model=RouteResponse)
async def route_preview(payload: RouteRequest) -> RouteResponse:
    """Routing spike endpoint — validates the core thesis without a DB."""
    return await route_ticket(payload)
