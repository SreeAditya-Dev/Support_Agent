"""Pydantic request/response schemas (API boundary only)."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, Field


class TicketStatus(StrEnum):
    new = "new"
    open = "open"
    pending = "pending"
    resolved = "resolved"
    closed = "closed"
    escalated = "escalated"


class TicketChannel(StrEnum):
    web = "web"
    email = "email"
    api = "api"


class TicketCreate(BaseModel):
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=20_000)
    channel: TicketChannel = TicketChannel.web
    requester_email: str | None = None


class Ticket(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    subject: str
    body: str
    status: TicketStatus = TicketStatus.new
    channel: TicketChannel = TicketChannel.web
    team: str | None = None
    confidence: float | None = None
    created_at: datetime = Field(default_factory=datetime.utcnow)


class RouteRequest(BaseModel):
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=20_000)
    customer_tier: str | None = None
    product: str | None = None


class RouteResponse(BaseModel):
    team: str
    confidence: float
    needs_review: bool
    severity: float | None = None
    churn_risk: float | None = None
    in_scope: float | None = None
    model: str
    latency_ms: int
    cost_usd: float


class KbIngestRequest(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    content: str = Field(min_length=1)
    source_url: str | None = None
    product: str | None = None
    version: str | None = None
    locale: str = "en"


class KbIngestResponse(BaseModel):
    document_id: UUID
    chunk_count: int
    embedding_model: str
    dimensions: int


class KbSearchRequest(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = 10


class KbSearchHit(BaseModel):
    chunk_id: str
    score: float
    text: str


class ProviderStatus(BaseModel):
    decision: str
    embedding: str
    generation: str
