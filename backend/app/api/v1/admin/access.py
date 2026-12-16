"""Role presets: `GET /admin/roles`, `PATCH /admin/roles/{role}`, reset (plan §7/§9).

Owner is full-catalog and immutable; requester is fixed; only the agent preset is
editable. Every mutation writes one `audit_log` row (`ACCESS_UPDATED`, entity
`role_preset`).
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbSession, subject_org_id
from app.api.v1.admin.deps import AccessAdmin
from app.domain.schemas import (
    CapabilityRead,
    RolePresetRead,
    RolePresetUpdate,
    RolesResponse,
)
from app.repositories import access as access_repo
from app.repositories import audit as audit_repo
from app.services import policy

router = APIRouter(prefix="/roles", tags=["admin"])

_EDITABLE_ROLES = (policy.AGENT, policy.REQUESTER)


def _catalog() -> list[CapabilityRead]:
    return [
        CapabilityRead(key=item.key, label=item.label, group=item.group)
        for item in policy.CAPABILITIES.values()
    ]


async def _preset_views(db: AsyncSession, org_id: UUID) -> list[RolePresetRead]:
    """All three presets, falling back to policy defaults for missing rows.

    The owner row always reports the full catalog: a stale stored row can never
    make the owner look reduced in the Access screen.
    """
    stored = {
        row.role: row
        for row in await access_repo.list_role_presets(db, org_id=org_id)
    }
    defaults = policy.catalog_defaults()
    views: list[RolePresetRead] = []
    for role in (policy.OWNER, policy.AGENT, policy.REQUESTER):
        row = stored.get(role)
        if role == policy.OWNER:
            capabilities = defaults[policy.OWNER]
        elif row is not None:
            capabilities = sorted(row.capabilities)
        else:
            capabilities = defaults[role]
        views.append(
            RolePresetRead(
                role=role,
                capabilities=capabilities,
                updated_at=row.updated_at if row is not None else None,
                updated_by=row.updated_by if row is not None else None,
            )
        )
    return views


async def _roles_response(db: AsyncSession, org_id: UUID) -> RolesResponse:
    return RolesResponse(
        presets=await _preset_views(db, org_id),
        defaults=policy.catalog_defaults(),
        catalog=_catalog(),
    )


@router.get("", response_model=RolesResponse)
async def get_roles(subject: AccessAdmin, db: DbSession) -> RolesResponse:
    return await _roles_response(db, subject_org_id(subject))


@router.patch("/{role}", response_model=RolePresetRead)
async def update_role_preset(
    role: str,
    payload: RolePresetUpdate,
    subject: AccessAdmin,
    db: DbSession,
) -> RolePresetRead:
    org_id = subject_org_id(subject)
    if role not in policy.ROLE_PRESETS:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Role not found"
        )
    if role == policy.OWNER:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The owner preset is immutable",
        )
    try:
        validated = policy.validate_preset_update(role, payload.capabilities)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    views = await _preset_views(db, org_id)
    before_caps = next(view.capabilities for view in views if view.role == role)
    after_caps = sorted(validated)
    if after_caps != before_caps:
        await access_repo.upsert_role_preset(
            db,
            org_id=org_id,
            role=role,
            capabilities=after_caps,
            updated_by=subject.user_id,
        )
        await audit_repo.record(
            db,
            org_id=org_id,
            actor_id=subject.user_id,
            action=audit_repo.ACCESS_UPDATED,
            entity="role_preset",
            before={"role": role, "capabilities": before_caps},
            after={"role": role, "capabilities": after_caps},
        )

    refreshed = await _preset_views(db, org_id)
    return next(view for view in refreshed if view.role == role)


@router.post("/reset", response_model=RolesResponse)
async def reset_role_presets(subject: AccessAdmin, db: DbSession) -> RolesResponse:
    """Restore agent/requester defaults; the owner row is never touched."""
    org_id = subject_org_id(subject)
    views = await _preset_views(db, org_id)
    before = {
        view.role: view.capabilities
        for view in views
        if view.role in _EDITABLE_ROLES
    }
    restored = await access_repo.reset_role_presets(
        db, org_id=org_id, updated_by=subject.user_id
    )
    await audit_repo.record(
        db,
        org_id=org_id,
        actor_id=subject.user_id,
        action=audit_repo.ACCESS_UPDATED,
        entity="role_preset",
        before=before,
        after=restored,
        metadata={"reset": True},
    )
    return await _roles_response(db, org_id)
