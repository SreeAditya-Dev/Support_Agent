"""Audit log read surface (`GET /admin/audit`)."""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.api.deps import DbSession, subject_org_id
from app.api.v1.admin.deps import AuditReader
from app.domain.schemas import AuditLogRead
from app.repositories import audit as audit_repo

router = APIRouter(prefix="/audit", tags=["admin"])


@router.get("", response_model=list[AuditLogRead])
async def list_audit_entries(
    subject: AuditReader,
    db: DbSession,
    action: str | None = None,
    entity: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
) -> list[AuditLogRead]:
    entries = await audit_repo.list_entries(
        db,
        org_id=subject_org_id(subject),
        action=action,
        entity=entity,
        limit=limit,
    )
    return [AuditLogRead.model_validate(entry) for entry in entries]
