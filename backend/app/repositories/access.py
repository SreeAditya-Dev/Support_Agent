"""Access-model persistence: role presets, overrides, agent profiles, cap counts.

Every statement is org-scoped. Capability *names* are validated in
``app.services.policy`` before rows reach this module; this layer stores what it is
given and leaves composition to the policy module.

The daily suggestion cap is counted from Postgres (plan §7): no Redis counter, and
the boundary is the UTC day, matching the SQL in the plan.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from uuid import UUID

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import (
    AgentProfile,
    KbDocument,
    RolePreset,
    Suggestion,
    Ticket,
    UserPermissionOverride,
    utcnow,
)
from app.repositories import kb as kb_repo
from app.repositories import tickets as tickets_repo
from app.services import policy

# Postgres expression for 00:00 UTC of the current day, as timestamptz.
UTC_DAY_START = text(
    "(date_trunc('day', now() AT TIME ZONE 'utc') AT TIME ZONE 'utc')"
)


# --------------------------------------------------------------------------- #
# role presets
# --------------------------------------------------------------------------- #
def default_capabilities_for_role(role: str) -> list[str]:
    return sorted(policy.ROLE_PRESETS.get(role, frozenset()))


async def list_role_presets(
    session: AsyncSession, *, org_id: UUID
) -> list[RolePreset]:
    return list(
        await session.scalars(
            select(RolePreset)
            .where(RolePreset.org_id == org_id)
            .order_by(RolePreset.role)
        )
    )


async def get_role_preset(
    session: AsyncSession, *, org_id: UUID, role: str
) -> RolePreset | None:
    return await session.scalar(
        select(RolePreset).where(
            RolePreset.org_id == org_id, RolePreset.role == role
        )
    )


async def seed_role_presets(
    session: AsyncSession,
    *,
    org_id: UUID,
    updated_by: UUID | None = None,
) -> None:
    """Write the three default preset rows for a new org (idempotent)."""
    existing = {row.role for row in await list_role_presets(session, org_id=org_id)}
    for role in (policy.OWNER, policy.AGENT, policy.REQUESTER):
        if role in existing:
            continue
        session.add(
            RolePreset(
                org_id=org_id,
                role=role,
                capabilities=default_capabilities_for_role(role),
                updated_by=updated_by,
            )
        )
    await session.flush()


async def upsert_role_preset(
    session: AsyncSession,
    *,
    org_id: UUID,
    role: str,
    capabilities: Iterable[str],
    updated_by: UUID | None = None,
) -> RolePreset:
    row = await get_role_preset(session, org_id=org_id, role=role)
    values = sorted(set(capabilities))
    if row is None:
        row = RolePreset(
            org_id=org_id,
            role=role,
            capabilities=values,
            updated_by=updated_by,
        )
        session.add(row)
    else:
        row.capabilities = values
        row.updated_at = utcnow()
        row.updated_by = updated_by
    await session.flush()
    return row


async def reset_role_presets(
    session: AsyncSession,
    *,
    org_id: UUID,
    updated_by: UUID | None = None,
) -> dict[str, list[str]]:
    """Restore defaults for every editable role; the owner row is untouched."""
    restored: dict[str, list[str]] = {}
    for role in (policy.AGENT, policy.REQUESTER):
        defaults = default_capabilities_for_role(role)
        await upsert_role_preset(
            session,
            org_id=org_id,
            role=role,
            capabilities=defaults,
            updated_by=updated_by,
        )
        restored[role] = defaults
    return restored


# --------------------------------------------------------------------------- #
# per-user overrides
# --------------------------------------------------------------------------- #
async def list_overrides(
    session: AsyncSession, *, org_id: UUID, user_id: UUID
) -> list[UserPermissionOverride]:
    return list(
        await session.scalars(
            select(UserPermissionOverride)
            .where(
                UserPermissionOverride.org_id == org_id,
                UserPermissionOverride.user_id == user_id,
            )
            .order_by(UserPermissionOverride.capability)
        )
    )


async def list_overrides_for_org(
    session: AsyncSession, *, org_id: UUID
) -> list[UserPermissionOverride]:
    return list(
        await session.scalars(
            select(UserPermissionOverride).where(
                UserPermissionOverride.org_id == org_id
            )
        )
    )


async def replace_overrides(
    session: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    overrides: Mapping[str, str],
    created_by: UUID | None = None,
) -> list[UserPermissionOverride]:
    """Replace a user's override rows atomically (whole-profile PUT)."""
    await session.execute(
        delete(UserPermissionOverride).where(
            UserPermissionOverride.org_id == org_id,
            UserPermissionOverride.user_id == user_id,
        )
    )
    rows = [
        UserPermissionOverride(
            org_id=org_id,
            user_id=user_id,
            capability=capability,
            effect=effect,
            created_by=created_by,
        )
        for capability, effect in sorted(overrides.items())
    ]
    session.add_all(rows)
    await session.flush()
    return rows


# --------------------------------------------------------------------------- #
# agent profiles
# --------------------------------------------------------------------------- #
async def get_agent_profile(
    session: AsyncSession, *, org_id: UUID, user_id: UUID
) -> AgentProfile | None:
    return await session.scalar(
        select(AgentProfile).where(
            AgentProfile.org_id == org_id, AgentProfile.user_id == user_id
        )
    )


async def list_agent_profiles(
    session: AsyncSession,
    *,
    org_id: UUID,
    user_ids: Sequence[UUID] | None = None,
) -> list[AgentProfile]:
    statement = select(AgentProfile).where(AgentProfile.org_id == org_id)
    if user_ids is not None:
        if not user_ids:
            return []
        statement = statement.where(AgentProfile.user_id.in_(list(user_ids)))
    return list(await session.scalars(statement))


async def upsert_agent_profile(
    session: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    all_departments: bool,
    knowledge_mode: str,
    knowledge_department_ids: Iterable[UUID],
    suggestion_accept_threshold: Decimal | float,
    max_daily_suggestions: int | None,
    notes: str = "",
    updated_by: UUID | None = None,
) -> AgentProfile:
    row = await get_agent_profile(session, org_id=org_id, user_id=user_id)
    knowledge_ids = sorted(set(knowledge_department_ids))
    threshold = Decimal(str(suggestion_accept_threshold)).quantize(Decimal("0.001"))
    if row is None:
        row = AgentProfile(
            user_id=user_id,
            org_id=org_id,
            all_departments=all_departments,
            knowledge_mode=knowledge_mode,
            knowledge_department_ids=knowledge_ids,
            suggestion_accept_threshold=threshold,
            max_daily_suggestions=max_daily_suggestions,
            notes=notes,
            updated_by=updated_by,
        )
        session.add(row)
    else:
        row.all_departments = all_departments
        row.knowledge_mode = knowledge_mode
        row.knowledge_department_ids = knowledge_ids
        row.suggestion_accept_threshold = threshold
        row.max_daily_suggestions = max_daily_suggestions
        row.notes = notes
        row.updated_at = utcnow()
        row.updated_by = updated_by
    await session.flush()
    return row


# --------------------------------------------------------------------------- #
# suggestion cap + preview counts
# --------------------------------------------------------------------------- #
async def count_suggestions_today(
    session: AsyncSession, *, org_id: UUID, user_id: UUID
) -> int:
    """Generations requested by ``user_id`` since 00:00 UTC today."""
    return int(
        await session.scalar(
            select(func.count())
            .select_from(Suggestion)
            .where(
                Suggestion.org_id == org_id,
                Suggestion.requested_by == user_id,
                Suggestion.created_at >= UTC_DAY_START,
            )
        )
        or 0
    )


async def count_visible_tickets(
    session: AsyncSession, *, org_id: UUID, subject: policy.Subject
) -> int:
    """Ticket count with the target subject's exact list predicate."""
    statement = select(func.count()).select_from(Ticket).where(Ticket.org_id == org_id)
    if policy.allowed(subject, policy.TICKET_VIEW):
        statement = statement.where(
            *tickets_repo.visibility_filters(policy.ticket_scope(subject))
        )
    elif policy.allowed(subject, policy.TICKET_VIEW_OWN) and subject.user_id is not None:
        statement = statement.where(Ticket.requester_id == subject.user_id)
    else:
        return 0
    return int(await session.scalar(statement) or 0)


async def count_visible_documents(
    session: AsyncSession, *, org_id: UUID, subject: policy.Subject
) -> int:
    """KB document count with the target subject's exact retrieval scope."""
    if not policy.allowed(subject, policy.KB_READ):
        return 0
    filters = kb_repo.scope_filters(policy.retrieval_scope(subject))
    statement = (
        select(func.count())
        .select_from(KbDocument)
        .where(KbDocument.org_id == org_id, *filters)
    )
    return int(await session.scalar(statement) or 0)
