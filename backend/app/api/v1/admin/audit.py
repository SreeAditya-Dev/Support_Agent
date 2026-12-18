"""Audit log read surface (`GET /admin/audit`, plan §10.2).

Newest first, cursor paginated. The cursor is ``(created_at, id)`` so rows that
share a timestamp neither repeat nor vanish between pages. Secrets are already
redacted at write time; this module only shapes the response.
"""

from __future__ import annotations

import base64
import binascii
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbSession, subject_org_id
from app.api.v1.admin.deps import AuditReader
from app.domain.models import AuditLog, User
from app.domain.schemas import AuditLogRead, AuditPage
from app.repositories import audit as audit_repo

router = APIRouter(prefix="/audit", tags=["admin"])


def encode_cursor(entry: AuditLog) -> str:
    raw = f"{entry.created_at.isoformat()}|{entry.id}".encode("ascii")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("ascii")
        created_at, entry_id = raw.rsplit("|", 1)
        return datetime.fromisoformat(created_at), UUID(entry_id)
    except (ValueError, binascii.Error) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid audit cursor"
        ) from exc


def serialize_entry(entry: AuditLog, actor_name: str | None = None) -> AuditLogRead:
    """Explicit mapping: the ORM attribute is ``metadata_`` (see schemas)."""
    return AuditLogRead(
        id=entry.id,
        org_id=entry.org_id,
        actor_id=entry.actor_id,
        actor_name=actor_name,
        action=entry.action,
        entity=entry.entity,
        entity_id=entry.entity_id,
        before=entry.before,
        after=entry.after,
        metadata=entry.metadata_ or {},
        created_at=entry.created_at,
    )


async def actor_names(
    db: AsyncSession, org_id: UUID, entries: list[AuditLog]
) -> dict[UUID, str]:
    """One query for every actor on the page (display name, never email)."""
    ids = {entry.actor_id for entry in entries if entry.actor_id is not None}
    if not ids:
        return {}
    rows = await db.execute(
        select(User.id, User.name).where(User.org_id == org_id, User.id.in_(ids))
    )
    return {user_id: name for user_id, name in rows.all()}


@router.get("", response_model=AuditPage)
async def list_audit_entries(
    subject: AuditReader,
    db: DbSession,
    action: str | None = None,
    entity: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> AuditPage:
    org_id = subject_org_id(subject)
    entries = await audit_repo.list_entries(
        db,
        org_id=org_id,
        action=action,
        entity=entity,
        since=since,
        until=until,
        limit=limit,
        cursor=decode_cursor(cursor) if cursor else None,
    )
    page = entries[:limit]
    names = await actor_names(db, org_id, page)
    return AuditPage(
        items=[serialize_entry(entry, names.get(entry.actor_id)) for entry in page],
        next_cursor=encode_cursor(page[-1]) if len(entries) > limit and page else None,
    )
