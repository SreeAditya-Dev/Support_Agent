"""Pydantic request/response schemas (API boundary only)."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# `EmailStr` (email-validator) rejects reserved special-use TLDs such as
# `.test`, which the seed accounts in `.env.example` use. A structural check is
# enough for a login identifier: the address is only ever compared to a stored
# value, never used to send mail.
EmailAddress = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        min_length=3,
        max_length=320,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    ),
]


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
    # Honoured for owner/agent only; a requester always opens their own ticket.
    requester_email: EmailAddress | None = None


class Ticket(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    subject: str
    body: str
    status: TicketStatus = TicketStatus.new
    channel: TicketChannel = TicketChannel.web
    team: str | None = None
    confidence: float | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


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


# --------------------------------------------------------------------------- #
# auth + tenancy
# --------------------------------------------------------------------------- #
class UserRole(StrEnum):
    owner = "owner"
    agent = "agent"
    requester = "requester"


class OrganizationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    slug: str
    plan: str


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    org_id: UUID
    email: str
    name: str
    locale: str
    role: UserRole
    created_at: datetime


class MeResponse(BaseModel):
    user: UserRead
    org: OrganizationRead


class RegisterRequest(BaseModel):
    """Bootstrap endpoint: creates an organization and its first owner."""

    org_name: str = Field(min_length=1, max_length=120)
    email: EmailAddress
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(default="", max_length=120)


class LoginRequest(BaseModel):
    email: EmailAddress
    password: str = Field(min_length=1, max_length=128)
    # Required only when the same email exists in more than one tenant.
    org_slug: str | None = Field(default=None, max_length=64)


class AdminUserCreate(BaseModel):
    email: EmailAddress
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(default="", max_length=120)
    role: UserRole = UserRole.requester


class UserListResponse(BaseModel):
    items: list[UserRead]


# --------------------------------------------------------------------------- #
# teams
# --------------------------------------------------------------------------- #
class TeamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=500)
    keywords: list[str] = Field(default_factory=list, max_length=50)
    active: bool = True


class TeamUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=500)
    keywords: list[str] | None = Field(default=None, max_length=50)
    active: bool | None = None


class TeamRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    org_id: UUID
    name: str
    description: str
    keywords: list[str]
    active: bool


# --------------------------------------------------------------------------- #
# tickets
# --------------------------------------------------------------------------- #
class TicketPriority(StrEnum):
    low = "low"
    normal = "normal"
    high = "high"
    urgent = "urgent"


class TicketPatch(BaseModel):
    status: TicketStatus | None = None
    priority: TicketPriority | None = None
    team_id: UUID | None = None
    assignee_id: UUID | None = None


class MessageCreate(BaseModel):
    body: str = Field(min_length=1, max_length=20_000)
    is_internal: bool = False


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    ticket_id: UUID
    author_id: UUID | None
    role: UserRole
    body: str
    is_internal: bool
    created_at: datetime


class RoutingInfo(BaseModel):
    model: str
    predicted_team: str | None
    confidence: float | None
    created_at: datetime


class TicketDetail(Ticket):
    """Ticket + conversation. `messages` is visibility-filtered per role."""

    priority: TicketPriority | None = None
    requester_id: UUID | None = None
    assignee_id: UUID | None = None
    team_id: UUID | None = None
    language: str | None = None
    resolved_at: datetime | None = None
    messages: list[MessageRead] = Field(default_factory=list)
    routing: RoutingInfo | None = None

