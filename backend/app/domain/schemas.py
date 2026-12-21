"""Pydantic request/response schemas (API boundary only)."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# Re-exported for type convenience
__all__ = [
    "RouteRequest",
    "RouteResponse",
    "AnalyticsSummaryResponse",
    "RoutingAnalyticsResponse",
    "RoutingBandCounts",
    "RoutingTeamStat",
]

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
    # True when instruction-override text was detected and removed before
    # routing (PLAN.md §12). Such tickets never land in the auto band.
    injection_suspected: bool = False
    # Three-band decision (PLAN.md §5.3): "auto" | "review" | "human"
    decision: str = "review"
    margin: float = 1.0
    severity: float | None = None
    churn_risk: float | None = None
    in_scope: float | None = None
    # Full team probability distribution from the Decision provider.
    probabilities: dict[str, object] = Field(default_factory=dict)
    # Which fallback stage produced this result: "decision" | "generation" | "none"
    fallback_stage: str = "decision"
    model: str
    latency_ms: int
    cost_usd: float


# --------------------------------------------------------------------------- #
# knowledge base
# --------------------------------------------------------------------------- #
class KbSourceType(StrEnum):
    """How a document's text was obtained. Stored verbatim in `source_type`."""

    text = "text"
    markdown = "markdown"
    pdf = "pdf"
    html = "html"


class KbDocumentStatus(StrEnum):
    pending = "pending"
    ready = "ready"
    failed = "failed"


class KbClassification(StrEnum):
    """Who may quote a document. Enforced in retrieval SQL (plan §4.3)."""

    public = "public"
    internal = "internal"
    restricted = "restricted"


class KbIngestRequest(BaseModel):
    """JSON paste path (`POST /kb/documents`)."""

    title: str = Field(min_length=1, max_length=300)
    content: str = Field(min_length=1, max_length=5_000_000)
    source_url: str | None = Field(default=None, max_length=2048)
    product: str | None = Field(default=None, max_length=120)
    version: str | None = Field(default=None, max_length=64)
    locale: str = Field(default="en", max_length=16)
    department_id: UUID | None = None
    classification: KbClassification = KbClassification.internal


class KbSourceCreate(BaseModel):
    """URL ingestion (`POST /kb/sources`). `http`/`https` only."""

    url: str = Field(min_length=8, max_length=2048)
    title: str | None = Field(default=None, max_length=300)
    product: str | None = Field(default=None, max_length=120)
    version: str | None = Field(default=None, max_length=64)
    locale: str = Field(default="en", max_length=16)
    department_id: UUID | None = None
    classification: KbClassification = KbClassification.internal


class KbDocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    source_type: str
    source_url: str | None
    product: str | None
    version: str | None
    locale: str
    status: KbDocumentStatus
    content_hash: str | None
    updated_at: datetime
    chunk_count: int = 0
    department_id: UUID | None = None
    classification: KbClassification = KbClassification.internal


class KbIngestResponse(BaseModel):
    document_id: UUID
    chunk_count: int
    embedding_model: str
    dimensions: int
    status: KbDocumentStatus = KbDocumentStatus.ready
    source_type: KbSourceType = KbSourceType.text
    # True when an identical document (same org, same content hash) already
    # existed and nothing new was written.
    reused: bool = False


class KbReindexResponse(BaseModel):
    document_id: UUID
    chunk_count: int
    embedding_model: str
    dimensions: int


class KbReindexAllResponse(BaseModel):
    """Result of re-embedding every ready document (§8.5)."""

    documents: int
    chunks: int
    embedding_model: str | None = None
    failed: int = 0


class KbSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=8, ge=1, le=50)
    # Applied as SQL filters *before* ranking; never post-filters.
    product: str | None = Field(default=None, max_length=120)
    version: str | None = Field(default=None, max_length=64)
    locale: str | None = Field(default=None, max_length=16)
    max_per_document: int = Field(default=3, ge=1, le=20)


class KbSearchHit(BaseModel):
    chunk_id: str
    score: float
    text: str
    document_id: str | None = None
    document_title: str | None = None
    section_path: str | None = None
    chunk_index: int | None = None
    # Per-retriever scores, kept for debugging the hybrid merge.
    vector_score: float | None = None
    text_score: float | None = None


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
    active: bool = True
    created_at: datetime


class ScopeRead(BaseModel):
    """ABAC scope of the current session. Phase 0 fills this from role defaults.

    Defaults are the deny-everything scope, so a payload built without an explicit
    scope never accidentally widens access.
    """

    all_departments: bool = False
    department_ids: list[UUID] = Field(default_factory=list)
    lead_department_ids: list[UUID] = Field(default_factory=list)
    knowledge_mode: str = "departments"
    knowledge_department_ids: list[UUID] = Field(default_factory=list)


class MeResponse(BaseModel):
    user: UserRead
    org: OrganizationRead
    capabilities: list[str] = Field(default_factory=list)
    scope: ScopeRead = Field(default_factory=ScopeRead)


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
# access model (Phase 2)
# --------------------------------------------------------------------------- #
class AdminUserDepartment(BaseModel):
    id: UUID
    name: str
    is_lead: bool = False


class AdminUserProfileSummary(BaseModel):
    """Effective scope summary rendered in the People table."""

    all_departments: bool
    knowledge_mode: Literal["all", "departments"]
    suggestion_accept_threshold: float = 0.85
    max_daily_suggestions: int | None = None


class AdminUserRead(UserRead):
    departments: list[AdminUserDepartment] = Field(default_factory=list)
    profile: AdminUserProfileSummary


class AdminUserListResponse(BaseModel):
    items: list[AdminUserRead]


class AdminUserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    role: UserRole | None = None
    active: bool | None = None


class AgentProfileDepartment(BaseModel):
    id: UUID
    name: str
    is_lead: bool = False


class AgentProfileRead(BaseModel):
    """Merged view for `GET /admin/users/{id}/profile` (plan §7)."""

    user_id: UUID
    org_id: UUID
    email: str
    name: str
    role: UserRole
    active: bool
    departments: list[AgentProfileDepartment] = Field(default_factory=list)
    all_departments: bool
    knowledge_mode: Literal["all", "departments"]
    knowledge_department_ids: list[UUID] = Field(default_factory=list)
    overrides: dict[str, str] = Field(default_factory=dict)
    suggestion_accept_threshold: float = 0.85
    max_daily_suggestions: int | None = None
    notes: str = ""
    # Capabilities the role grants before this user's overrides (Controls tab
    # shows the inherited value beside each tri-state control).
    role_capabilities: list[str] = Field(default_factory=list)


class AgentProfileDepartmentInput(BaseModel):
    department_id: UUID
    is_lead: bool = False


class AgentProfileUpdate(BaseModel):
    """Whole-profile write for `PUT /admin/users/{id}/profile`."""

    role: UserRole | None = None
    departments: list[AgentProfileDepartmentInput] = Field(
        default_factory=list, max_length=500
    )
    all_departments: bool = False
    knowledge_mode: Literal["all", "departments"] = "departments"
    knowledge_department_ids: list[UUID] = Field(default_factory=list, max_length=500)
    overrides: dict[str, Literal["grant", "deny"]] = Field(default_factory=dict)
    suggestion_accept_threshold: float = Field(default=0.85, ge=0, le=1)
    max_daily_suggestions: int | None = Field(default=None, ge=1, le=100_000)
    notes: str = Field(default="", max_length=2000)


class UserPreviewResponse(BaseModel):
    tickets_visible: int
    documents_visible: int
    capabilities: list[str] = Field(default_factory=list)


class CapabilityRead(BaseModel):
    key: str
    label: str
    group: str


class RolePresetRead(BaseModel):
    role: str
    capabilities: list[str] = Field(default_factory=list)
    updated_at: datetime | None = None
    updated_by: UUID | None = None


class RolesResponse(BaseModel):
    presets: list[RolePresetRead] = Field(default_factory=list)
    defaults: dict[str, list[str]] = Field(default_factory=dict)
    catalog: list[CapabilityRead] = Field(default_factory=list)


class RolePresetUpdate(BaseModel):
    capabilities: list[str] = Field(default_factory=list, max_length=100)


# --------------------------------------------------------------------------- #
# teams
# --------------------------------------------------------------------------- #
class TeamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=500)
    keywords: list[str] = Field(default_factory=list, max_length=50)
    active: bool = True
    department_id: UUID | None = None


class TeamUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=500)
    keywords: list[str] | None = Field(default=None, max_length=50)
    active: bool | None = None
    department_id: UUID | None = None


class TeamRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    org_id: UUID
    name: str
    description: str
    keywords: list[str]
    active: bool
    department_id: UUID | None = None


# --------------------------------------------------------------------------- #
# departments
# --------------------------------------------------------------------------- #
class DepartmentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    parent_id: UUID | None = None
    description: str = Field(default="", max_length=500)
    active: bool = True


class DepartmentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    parent_id: UUID | None = None
    description: str | None = Field(default=None, max_length=500)
    active: bool | None = None


class DepartmentCounts(BaseModel):
    """What blocks a delete. All zeros means the department can go."""

    children: int = 0
    teams: int = 0
    tickets: int = 0
    documents: int = 0
    members: int = 0


class DepartmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    org_id: UUID
    parent_id: UUID | None
    name: str
    slug: str
    description: str
    active: bool
    created_at: datetime
    counts: DepartmentCounts = Field(default_factory=DepartmentCounts)


class DepartmentNode(DepartmentRead):
    children: list[DepartmentNode] = Field(default_factory=list)


class DepartmentMember(BaseModel):
    user_id: UUID
    is_lead: bool = False


class DepartmentMemberRead(DepartmentMember):
    name: str = ""
    email: str = ""
    role: UserRole


class DepartmentMembersUpdate(BaseModel):
    """Replace the whole membership set. Leads must also be members."""

    members: list[DepartmentMember] = Field(default_factory=list, max_length=500)


# --------------------------------------------------------------------------- #
# audit
# --------------------------------------------------------------------------- #
class AuditLogRead(BaseModel):
    """One audit row, already redacted at write time.

    Built field-by-field (never ``from_attributes``): the ORM attribute is
    ``metadata_`` because ``metadata`` is SQLAlchemy's declarative namespace.
    """

    id: UUID
    org_id: UUID
    actor_id: UUID | None
    actor_name: str | None = None
    action: str
    entity: str
    entity_id: UUID | None
    before: dict[str, object] | None
    after: dict[str, object] | None
    metadata: dict[str, object] = Field(default_factory=dict)
    created_at: datetime


class AuditPage(BaseModel):
    """Cursor page; ``next_cursor`` is opaque and absent on the last page."""

    items: list[AuditLogRead]
    next_cursor: str | None = None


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
    department_id: UUID | None = None
    language: str | None = None
    resolved_at: datetime | None = None
    messages: list[MessageRead] = Field(default_factory=list)
    routing: RoutingInfo | None = None
    suggestions: list[SuggestionRead] = Field(default_factory=list)
    # Feedback rows, newest first. Only visible to agents/owners.
    feedback: list[FeedbackRead] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# suggestions
# --------------------------------------------------------------------------- #

class SuggestionStatus(StrEnum):
    pending = "pending"
    accepted = "accepted"
    rejected = "rejected"
    escalated = "escalated"


class SuggestionRead(BaseModel):
    """Suggestion summary included in TicketDetail.suggestions."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: SuggestionStatus
    answer: str | None
    edited_answer: str | None
    citations: list[str] = Field(default_factory=list)
    confidence: float | None
    groundedness: float | None
    model: str | None
    accepted_by: UUID | None
    created_at: datetime


class GenerateSuggestionRequest(BaseModel):
    """Body for POST /tickets/{ticket_id}/suggestions (may be empty)."""

    pass


class AcceptSuggestionRequest(BaseModel):
    """Body for POST /suggestions/{suggestion_id}/accept."""

    answer: str | None = Field(
        default=None,
        description="Edited answer text; omit to accept the original answer.",
    )


class RejectReasonCode(StrEnum):
    # Original five values -- the frontend already sends these; do not remove.
    inaccurate = "inaccurate"
    unsupported = "unsupported"
    too_vague = "too_vague"
    wrong_tone = "wrong_tone"
    other = "other"
    # Week 5 additions (PLAN §6.7 vocabulary).
    wrong_team = "wrong_team"
    missing_context = "missing_context"
    policy_risk = "policy_risk"


class RejectSuggestionRequest(BaseModel):
    """Body for POST /suggestions/{suggestion_id}/reject."""

    reason_code: RejectReasonCode
    comment: str | None = Field(default=None, max_length=2000)


# --------------------------------------------------------------------------- #
# routing analytics
# --------------------------------------------------------------------------- #
class RoutingBandCounts(BaseModel):
    auto: int = 0
    review: int = 0
    human: int = 0


class RoutingTeamStat(BaseModel):
    team: str
    count: int
    avg_confidence: float


class RoutingAnalyticsResponse(BaseModel):
    """Response for GET /analytics/routing."""

    total: int
    bands: RoutingBandCounts
    low_confidence_rate: float
    # None when the window holds no decisions with a recorded confidence.
    avg_confidence: float | None = None
    p95_latency_ms: float
    total_cost_usd: float
    cost_per_1k: float
    by_team: list[RoutingTeamStat]
    window: dict[str, str | None]


class AnalyticsSummaryResponse(BaseModel):
    """Response for GET /analytics/summary (PLAN §2.1 outcome metrics).

    Rates are 0-1 and null when their denominator is empty. `time_to_first_response`
    is seconds. `csat` and `reopen_rate` have no data model yet, so they are null.
    """

    total_tickets: int
    ai_tickets: int
    deflection_rate: float | None
    containment_rate: float | None
    human_touch_rate: float | None
    time_to_first_response: float | None
    csat: float | None = None
    reopen_rate: float | None = None
    window: dict[str, str | None]


# --------------------------------------------------------------------------- #
# Week 5: escalation, related tickets, feedback, cost analytics
# --------------------------------------------------------------------------- #

class EscalationReason(StrEnum):
    insufficient_context = "insufficient_context"
    low_confidence = "low_confidence"
    policy_risk = "policy_risk"
    customer_request = "customer_request"
    complex_case = "complex_case"
    other = "other"


class EscalateRequest(BaseModel):
    """Body for POST /tickets/{id}/escalate."""

    reason: EscalationReason
    note: str | None = Field(default=None, max_length=2000)


class EscalationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    ticket_id: UUID
    org_id: UUID
    reason: str
    confidence: float | None
    assigned_to: UUID | None
    sla_due_at: datetime | None
    created_at: datetime


class EscalateResponse(BaseModel):
    escalation: EscalationRead
    # Handoff summary written as an internal TicketMessage.
    summary: str


class RelatedTicket(BaseModel):
    """One entry in GET /tickets/{id}/related."""

    ticket_id: UUID
    subject: str
    status: str
    similarity: float
    # True when the Decision provider confirmed same underlying problem.
    verified: bool
    # Accepted suggestion answer (preferred) or last public agent message,
    # only populated for resolved tickets.
    prior_resolution: str | None = None
    # Citation chunk IDs from the accepted suggestion (may be empty).
    citations: list[str] = Field(default_factory=list)
    resolved_at: datetime | None = None


class FeedbackRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    ticket_id: UUID
    suggestion_id: UUID | None
    actor_id: UUID | None
    action: str
    reason_code: str | None
    comment: str | None
    created_at: datetime


# --------------------------------------------------------------------------- #
# Cost analytics
# --------------------------------------------------------------------------- #

class CostBreakdownItem(BaseModel):
    """One row in a by-purpose or by-model breakdown."""

    label: str
    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float


class CostAnalyticsResponse(BaseModel):
    """Response for GET /analytics/costs."""

    total_cost_usd: float
    total_calls: int
    # Distinct tickets with at least one recorded call in the window.
    tickets_with_calls: int
    # None when there are no model_calls rows with a ticket_id in this org.
    cost_per_ticket: float | None = None
    by_purpose: list[CostBreakdownItem]
    by_model: list[CostBreakdownItem]
    window: dict[str, str | None]


class FeedbackBreakdownItem(BaseModel):
    """One row in the by-reason-code breakdown (rejects only)."""

    label: str
    count: int


class FeedbackWeekItem(BaseModel):
    """Feedback counts for one ISO week bucket (week = Monday, ISO date)."""

    week: str
    accept: int = 0
    edit: int = 0
    reject: int = 0


class FeedbackAnalyticsResponse(BaseModel):
    """Response for GET /analytics/feedback."""

    total: int
    accept: int
    edit: int
    reject: int
    # None (not 0) when the window has no feedback rows, mirroring summary.
    accept_rate: float | None = None
    edit_rate: float | None = None
    reject_rate: float | None = None
    by_reason_code: list[FeedbackBreakdownItem]
    weekly: list[FeedbackWeekItem]
    window: dict[str, str | None]


# --------------------------------------------------------------------------- #
# Phase 3: provider configuration + model bindings (plan §8, §9)
# --------------------------------------------------------------------------- #

class ProviderKind(StrEnum):
    google = "google"
    anthropic = "anthropic"
    openai = "openai"
    nvidia = "nvidia"
    azure_openai = "azure_openai"
    openai_compatible = "openai_compatible"
    mistral = "mistral"


class ProviderCredentialStatus(StrEnum):
    unverified = "unverified"
    ok = "ok"
    error = "error"
    disabled = "disabled"


class BindingPurpose(StrEnum):
    decision = "decision"
    generation = "generation"
    embedding = "embedding"
    groundedness = "groundedness"


class ProviderCredentialRead(BaseModel):
    """Credential metadata — never the key itself (write-only)."""

    id: UUID
    org_id: UUID
    kind: ProviderKind
    label: str
    base_url: str | None
    has_key: bool
    last4: str | None
    fingerprint: str | None
    key_version: int
    status: ProviderCredentialStatus
    last_checked_at: str | None
    last_error: str | None
    extra: dict[str, object] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class ProviderCredentialCreate(BaseModel):
    kind: ProviderKind
    label: str = Field(min_length=1, max_length=120)
    base_url: str | None = None
    api_key: str | None = None


class ProviderCredentialUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=120)
    base_url: str | None = Field(default=None)
    change_base_url: bool = False
    api_key: str | None = Field(default=None)  # None=unchanged, ""=clear, otherwise=replace


class ModelBindingRead(BaseModel):
    purpose: BindingPurpose
    model_id: str
    params: dict[str, object] = Field(default_factory=dict)
    fallback_purpose: str | None = None
    fallback_model_id: str | None = None
    input_price_per_mtok: float | None = None
    output_price_per_mtok: float | None = None
    active: bool
    credential: ProviderCredentialRead | None = None
    updated_at: datetime
    #: True when an override or the code price table prices this model (§8.7).
    priced: bool = True
    #: False for decision/groundedness on chat models (plan §8.6).
    calibrated: bool = True


class ModelBindingUpsert(BaseModel):
    purpose: BindingPurpose
    credential_id: UUID
    model_id: str = Field(min_length=1)
    params: dict[str, object] = Field(default_factory=dict)
    fallback_credential_id: UUID | None = None
    fallback_model_id: str | None = None
    input_price_per_mtok: float | None = None
    output_price_per_mtok: float | None = None


class ModelBindingTestResult(BaseModel):
    purpose: BindingPurpose
    model_id: str
    provider: str
    passed: bool
    latency_ms: int
    detail: str | None = None
    dimensions: int | None = None
    model_id_returned: str | None = None


class ModelCatalogEntry(BaseModel):
    id: str
    label: str
    purposes: list[BindingPurpose]
    source: str  # "discovered" | "catalog" | "manual"
    context_window: int | None = None
    dimensions: int | None = None


class BudgetStatusRead(BaseModel):
    limit_usd: float
    spent_usd: float
    remaining_usd: float
    percent_used: float
    mode: str
    exceeded: bool
    warning: bool


# --------------------------------------------------------------------------- #
# admin overview + usage (plan §10.2, §8.7)
# --------------------------------------------------------------------------- #
class OverviewBudget(BudgetStatusRead):
    """Budget status plus the count of bindings with no price (§8.7)."""

    unpriced_bindings: int = 0


class OverviewCounts(BaseModel):
    people: int
    departments: int
    teams: int
    documents: int


class BindingProblem(BaseModel):
    """A configured model binding that cannot work right now."""

    purpose: str
    model_id: str
    provider: str
    reason: str


class AutoTriageSetting(BaseModel):
    """Two owner switches for new tickets: Decision routing, and the knowledge-base draft."""

    routing: bool = False
    draft: bool = False


class OverviewRead(BaseModel):
    org: OrganizationRead
    budget: OverviewBudget
    bindings: list[ModelBindingRead]
    counts: OverviewCounts
    recent_audit: list[AuditLogRead]
    auto_triage: AutoTriageSetting = AutoTriageSetting()


class UsageLine(BaseModel):
    purpose: str
    model: str
    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    #: False when neither a binding override nor the code table prices this model.
    priced: bool


class UsageRead(BaseModel):
    since: datetime
    total_usd: float
    unpriced_calls: int
    lines: list[UsageLine]

