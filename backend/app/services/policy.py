"""Authorization policy — the one place that decides who may do what.

The Dependency Rule, applied at module scale: this module imports nothing from the
application (no FastAPI, no SQLAlchemy, no Pydantic, no I/O), and every other layer
may depend on it. That is what makes the rules exhaustive to unit-test and identical
in the API, the retrieval path, and the UI contract.

Two independent questions are answered here:

* RBAC — may this subject perform this capability at all?  ``allowed``
* ABAC — may it do so on this particular row?  ``can_view_ticket``, ``can_read_document``,
  ``can_write_document``, ``in_department_scope``

Resource predicates take **primitive attributes** (ids, classifications), never ORM
objects: the policy must not learn the shape of the database. The adapters
(``app/api``) are responsible for handing in the values.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

OWNER = "owner"
AGENT = "agent"
REQUESTER = "requester"

# Fields a requester may touch on their own ticket, and the only status they may set.
REQUESTER_EDITABLE_FIELDS = frozenset({"status"})
REQUESTER_ALLOWED_STATUSES = frozenset({"closed"})

# Capabilities the code itself reasons about. Everything else is declarative.
ADMIN_ORG = "admin:org"
ADMIN_USERS = "admin:users"
ADMIN_DEPARTMENTS = "admin:departments"
ADMIN_ROUTING = "admin:routing"
ADMIN_AUDIT = "admin:audit"
TICKET_VIEW = "ticket:view"
TICKET_VIEW_OWN = "ticket:view_own"
TICKET_UPDATE = "ticket:update"
TICKET_CLOSE = "ticket:close"
TICKET_INTERNAL_NOTE = "ticket:internal_note"
TICKET_REROUTE = "ticket:reroute"
KB_READ = "kb:read"
KB_READ_RESTRICTED = "kb:read_restricted"
KB_INGEST = "kb:ingest"
KB_DELETE = "kb:delete"
WRITE_CAPABILITIES = frozenset({KB_INGEST, KB_DELETE})
# Who may create or delete an org-wide (department-less) document.
ALL_DEPARTMENTS_WRITERS = frozenset({ADMIN_ORG})

Classification = Literal["public", "internal", "restricted"]
KnowledgeMode = Literal["all", "departments"]


@dataclass(frozen=True, slots=True)
class Capability:
    key: str
    label: str
    group: str


# Capabilities are code-defined; owners toggle grants, never invent names. ``group``
# drives the admin editor's sections (plan section 4.1).
CAPABILITIES: dict[str, Capability] = {
    c.key: c
    for c in (
        Capability(TICKET_VIEW, "See internal tickets", "Tickets"),
        Capability(TICKET_VIEW_OWN, "See own submitted tickets", "Tickets"),
        Capability("ticket:create", "Create a ticket", "Tickets"),
        Capability("ticket:reply", "Reply publicly", "Tickets"),
        Capability(TICKET_INTERNAL_NOTE, "Read and write internal notes", "Tickets"),
        Capability(TICKET_UPDATE, "Change status, priority, or team", "Tickets"),
        Capability("ticket:assign", "Assign a ticket", "Tickets"),
        Capability(TICKET_REROUTE, "Re-run routing", "Tickets"),
        Capability(TICKET_CLOSE, "Close a ticket", "Tickets"),
        Capability("suggestion:generate", "Request an AI suggestion", "AI"),
        Capability("suggestion:accept", "Accept or edit a suggestion", "AI"),
        Capability("suggestion:reject", "Reject a suggestion", "AI"),
        Capability("escalation:create", "Escalate a ticket", "Escalations"),
        Capability("escalation:manage", "Work the escalation queue", "Escalations"),
        Capability(KB_READ, "Read and retrieve documents in scope", "Knowledge"),
        Capability(KB_READ_RESTRICTED, "Read restricted documents", "Knowledge"),
        Capability(KB_INGEST, "Ingest documents", "Knowledge"),
        Capability(KB_DELETE, "Delete documents", "Knowledge"),
        Capability("analytics:view", "Department-scoped analytics", "Analytics"),
        Capability("analytics:view_org", "Org-wide analytics", "Analytics"),
        Capability(ADMIN_ORG, "Full administration", "Administration"),
        Capability(ADMIN_USERS, "Manage people and roles", "Administration"),
        Capability(ADMIN_DEPARTMENTS, "Manage the department tree", "Administration"),
        Capability(ADMIN_ROUTING, "Manage teams and taxonomy", "Administration"),
        Capability("admin:models", "Manage providers and models", "Administration"),
        Capability("admin:access", "Edit role presets and overrides", "Administration"),
        Capability(ADMIN_AUDIT, "Read the audit log", "Administration"),
    )
}

# Seeded per org in Phase 2. Owner is *derived* from the catalog so a new capability
# can never be forgotten there — the failure mode would be an owner lockout.
OWNER_CAPABILITIES: frozenset[str] = frozenset(CAPABILITIES)

AGENT_CAPABILITIES: frozenset[str] = frozenset(
    {
        TICKET_VIEW,
        "ticket:create",
        "ticket:reply",
        TICKET_INTERNAL_NOTE,
        TICKET_UPDATE,
        "ticket:assign",
        TICKET_REROUTE,
        TICKET_CLOSE,
        "suggestion:generate",
        "suggestion:accept",
        "suggestion:reject",
        "escalation:create",
        "escalation:manage",
        KB_READ,
        KB_INGEST,
        "analytics:view",
    }
)

REQUESTER_CAPABILITIES: frozenset[str] = frozenset(
    {TICKET_VIEW_OWN, "ticket:create", "ticket:reply", TICKET_CLOSE}
)

ROLE_PRESETS: dict[str, frozenset[str]] = {
    OWNER: OWNER_CAPABILITIES,
    AGENT: AGENT_CAPABILITIES,
    REQUESTER: REQUESTER_CAPABILITIES,
}


@dataclass(frozen=True, slots=True)
class Subject:
    """Resolved caller: identity, granted capabilities, and ABAC scope.

    ``user_id`` is None only for role-level capability checks (presets, tests) where
    no identity exists; every request-time Subject carries the real id.
    """

    role: str
    capabilities: frozenset[str]
    user_id: UUID | None = None
    org_id: UUID | None = None
    department_ids: frozenset[UUID] = frozenset()
    lead_department_ids: frozenset[UUID] = frozenset()
    all_departments: bool = False
    knowledge_mode: KnowledgeMode = "departments"
    knowledge_department_ids: frozenset[UUID] = frozenset()


def expand(capabilities: frozenset[str]) -> frozenset[str]:
    """``admin:org`` implies every ``admin:*`` capability, so there is one umbrella.

    Non-admin capabilities are never implied: a grant must be explicit.
    """
    if ADMIN_ORG not in capabilities:
        return capabilities
    implied = {key for key in CAPABILITIES if key.startswith("admin:")}
    return capabilities | implied


def capabilities_for_role(role: str) -> frozenset[str]:
    """Grants for a role. Unknown roles get nothing (default deny)."""
    return expand(ROLE_PRESETS.get(role, frozenset()))


def subject_for_role(role: str, *, user_id: UUID | None = None) -> Subject:
    """Build a Subject from role defaults alone.

    Phase 0 has no grants or scope in the database yet, so every internal role sees the
    whole org — exactly today's behaviour. Phase 2 replaces this with the stored preset,
    overrides, and department membership; the shape of Subject does not change.
    """
    capabilities = capabilities_for_role(role)
    sees_org = TICKET_VIEW in capabilities
    return Subject(
        role=role,
        capabilities=capabilities,
        user_id=user_id,
        all_departments=sees_org,
        knowledge_mode="all" if sees_org else "departments",
    )


def subject_for_user(
    role: str,
    *,
    user_id: UUID,
    org_id: UUID | None = None,
    department_ids: frozenset[UUID] = frozenset(),
    lead_department_ids: frozenset[UUID] = frozenset(),
) -> Subject:
    """Build a Subject from the role preset plus the user's department membership.

    Phase 1 has no `agent_profiles` row yet (that is migration 0009), so knowledge scope
    is derived from membership: a scoped agent may quote what their departments hold, and
    an unscoped one may quote the whole org. Two rules keep this a *bridge* rather than a
    behaviour change:

    * an internal user with **no** membership rows stays org-wide, so nobody loses
      visibility the moment the migration lands (the backfill principle: hide nothing);
    * an owner is always org-wide, because scoping the only role that can undo a mistake
      is the one unrecoverable lockout (plan §4.2).
    """
    capabilities = capabilities_for_role(role)
    internal = TICKET_VIEW in capabilities
    all_departments = internal and (role == OWNER or not department_ids)
    knowledge_mode: KnowledgeMode = "all" if all_departments else "departments"
    return Subject(
        role=role,
        capabilities=capabilities,
        user_id=user_id,
        org_id=org_id,
        department_ids=frozenset(department_ids),
        lead_department_ids=frozenset(lead_department_ids),
        all_departments=all_departments,
        knowledge_mode=knowledge_mode,
        knowledge_department_ids=frozenset() if all_departments else frozenset(department_ids),
    )


@dataclass(frozen=True, slots=True)
class TicketScope:
    """What a query may return, derived once per request from a Subject.

    Repositories take this instead of a `Subject`: they need three booleans, not the
    caller's capabilities, and passing the whole subject invites a repository to start
    making permission decisions (plan §4.7).
    """

    viewer_id: UUID | None = None
    all_departments: bool = True
    department_ids: frozenset[UUID] = frozenset()


@dataclass(frozen=True, slots=True)
class RetrievalScope:
    """Filters applied to KB candidates *before* ranking, never after (plan §4.4)."""

    all_departments: bool = True
    department_ids: frozenset[UUID] = frozenset()
    allow_restricted: bool = False


def ticket_scope(subject: Subject) -> TicketScope:
    return TicketScope(
        viewer_id=subject.user_id,
        all_departments=subject.all_departments,
        department_ids=subject.department_ids,
    )


def retrieval_scope(subject: Subject) -> RetrievalScope:
    return RetrievalScope(
        all_departments=subject.knowledge_mode == "all",
        department_ids=subject.knowledge_department_ids,
        allow_restricted=allowed(subject, KB_READ_RESTRICTED),
    )


def allowed(subject: Subject, capability: str) -> bool:
    """Capability check. An unknown capability is denied, never raised."""
    return capability in subject.capabilities


def in_department_scope(subject: Subject, department_id: UUID | None) -> bool:
    """``None`` means org-wide, which every internal scope includes."""
    if subject.all_departments or department_id is None:
        return True
    return department_id in subject.department_ids


def can_view_ticket(
    subject: Subject,
    *,
    requester_id: UUID | None,
    assignee_id: UUID | None = None,
    department_id: UUID | None = None,
) -> bool:
    """Assignment grants visibility; it does not grant knowledge (see can_read_document)."""
    if allowed(subject, TICKET_VIEW):
        return in_department_scope(subject, department_id) or (
            assignee_id is not None and assignee_id == subject.user_id
        )
    if not allowed(subject, TICKET_VIEW_OWN):
        return False
    return requester_id is not None and requester_id == subject.user_id


def can_update_fields(subject: Subject, fields: set[str] | frozenset[str]) -> bool:
    if allowed(subject, TICKET_UPDATE):
        return True
    return allowed(subject, TICKET_CLOSE) and set(fields) <= REQUESTER_EDITABLE_FIELDS


def can_set_status(subject: Subject, new_status: str) -> bool:
    if allowed(subject, TICKET_UPDATE):
        return True
    return allowed(subject, TICKET_CLOSE) and new_status in REQUESTER_ALLOWED_STATUSES


def can_read_document(
    subject: Subject,
    *,
    department_id: UUID | None,
    classification: Classification = "internal",
) -> bool:
    if not allowed(subject, KB_READ):
        return False
    if classification == "restricted" and not allowed(subject, KB_READ_RESTRICTED):
        return False
    if subject.knowledge_mode == "all":
        return True
    return department_id is None or department_id in subject.knowledge_department_ids


def can_write_document(
    subject: Subject,
    capability: str,
    department_id: UUID | None,
) -> bool:
    """Write scope is narrower than read scope: membership, not knowledge.

    An org-wide (``None``) document is owner/``admin:org`` or ``all_departments`` territory,
    so nobody can park a document where a department cannot manage it.
    """
    if capability not in WRITE_CAPABILITIES:
        raise ValueError(f"not a knowledge write capability: {capability}")
    if not allowed(subject, capability):
        return False
    if ALL_DEPARTMENTS_WRITERS & subject.capabilities or subject.all_departments:
        return True
    return department_id is not None and department_id in subject.department_ids
