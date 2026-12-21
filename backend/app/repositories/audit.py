"""Append-only audit log.

Every administrative mutation records one row: who, what, on which entity, and the
before/after of the fields that actually changed. The application role has INSERT
and SELECT only (migration 0008 revokes UPDATE/DELETE), so this table is history,
not state — a handler cannot rewrite what happened.

`before`/`after` must never carry secrets (passwords, API keys). Callers pass only
the diff of fields that were changed, which also keeps the rows small enough to
render in the audit screen without paging tricks.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import AuditLog

# Actions are free-form strings, but keeping the vocabulary short makes the audit
# screen filterable and the tests readable.
USER_CREATED = "user.created"
USER_UPDATED = "user.updated"
DEPARTMENT_CREATED = "department.created"
DEPARTMENT_UPDATED = "department.updated"
DEPARTMENT_DELETED = "department.deleted"
DEPARTMENT_MEMBERS_SET = "department.members_set"
TEAM_CREATED = "team.created"
TEAM_UPDATED = "team.updated"
ACCESS_UPDATED = "access.updated"
AUTO_TRIAGE_CHANGED = "auto_triage.changed"


async def record(
    session: AsyncSession,
    *,
    org_id: UUID,
    actor_id: UUID | None,
    action: str,
    entity: str,
    entity_id: UUID | None = None,
    before: Mapping[str, Any] | None = None,
    after: Mapping[str, Any] | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> AuditLog:
    entry = AuditLog(
        org_id=org_id,
        actor_id=actor_id,
        action=action,
        entity=entity,
        entity_id=entity_id,
        before=dict(before) if before is not None else None,
        after=dict(after) if after is not None else None,
        metadata_=dict(metadata or {}),
    )
    session.add(entry)
    await session.flush()
    return entry


async def list_entries(
    session: AsyncSession,
    *,
    org_id: UUID,
    action: str | None = None,
    entity: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = 50,
    cursor: tuple[datetime, UUID] | None = None,
) -> list[AuditLog]:
    """Newest-first page; fetches ``limit + 1`` rows so the caller can tell
    whether another page exists without a second query.

    ``cursor`` is the ``(created_at, id)`` of the last row already shown, which
    keeps ties on identical timestamps from repeating or skipping rows.
    """
    statement = (
        select(AuditLog)
        .where(AuditLog.org_id == org_id)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(limit + 1)
    )
    if action is not None:
        statement = statement.where(AuditLog.action == action)
    if entity is not None:
        statement = statement.where(AuditLog.entity == entity)
    if since is not None:
        statement = statement.where(AuditLog.created_at >= since)
    if until is not None:
        statement = statement.where(AuditLog.created_at <= until)
    if cursor is not None:
        created_at, entry_id = cursor
        statement = statement.where(
            or_(
                AuditLog.created_at < created_at,
                and_(AuditLog.created_at == created_at, AuditLog.id < entry_id),
            )
        )
    return list(await session.scalars(statement))
