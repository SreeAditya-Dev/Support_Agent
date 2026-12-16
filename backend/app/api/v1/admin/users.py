"""People administration: users, the merged agent profile, and scope preview.

Endpoints (plan §7/§9):

* ``GET  /admin/users``                 list + role + departments + profile summary
* ``POST /admin/users``                 create a user (existing behaviour)
* ``PATCH /admin/users/{id}``           name / role / active (last-owner guard)
* ``GET  /admin/users/{id}/profile``    merged role + departments + scope + overrides
* ``PUT  /admin/users/{id}/profile``    whole-profile transactional write
* ``GET  /admin/users/{id}/preview``    visible tickets/documents + effective capabilities

Cross-tenant ids are a 404, never a 403. Every mutation writes one `audit_log`
row; the last active owner can never be demoted or deactivated.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbSession, build_subject, subject_org_id
from app.api.v1.admin.deps import UserAdmin
from app.domain.models import AgentProfile, User
from app.domain.schemas import (
    AdminUserCreate,
    AdminUserDepartment,
    AdminUserListResponse,
    AdminUserProfileSummary,
    AdminUserRead,
    AdminUserUpdate,
    AgentProfileDepartment,
    AgentProfileRead,
    AgentProfileUpdate,
    UserPreviewResponse,
)
from app.repositories import access as access_repo
from app.repositories import audit as audit_repo
from app.repositories import departments as departments_repo
from app.repositories import users as users_repo
from app.services import policy
from app.services.accounts import provision_user

router = APIRouter(prefix="/users", tags=["admin"])

_PROFILE_FIELDS = frozenset(
    {
        "all_departments",
        "knowledge_mode",
        "knowledge_department_ids",
        "suggestion_accept_threshold",
        "max_daily_suggestions",
        "notes",
    }
)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
async def _get_user_or_404(db: AsyncSession, *, org_id: UUID, user_id: UUID) -> User:
    user = await users_repo.get_user(db, org_id=org_id, user_id=user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )
    return user


async def _departments_by_user(
    db: AsyncSession, *, org_id: UUID, user_ids: list[UUID]
) -> dict[UUID, list[AdminUserDepartment]]:
    mapping: dict[UUID, list[AdminUserDepartment]] = defaultdict(list)
    rows = await departments_repo.memberships_with_departments(
        db, org_id=org_id, user_ids=user_ids
    )
    for membership, department in rows:
        mapping[membership.user_id].append(
            AdminUserDepartment(
                id=department.id,
                name=department.name,
                is_lead=membership.is_lead,
            )
        )
    return mapping


def _effective_scope(
    user: User,
    department_ids: list[UUID],
    profile: AgentProfile | None,
) -> tuple[bool, Literal["all", "departments"], list[UUID]]:
    """The scope the policy would actually apply, matching `subject_for_user`."""
    if user.role == policy.OWNER:
        return True, "all", []
    if user.role == policy.REQUESTER:
        return False, "departments", []
    if profile is not None:
        mode: Literal["all", "departments"] = (
            "all" if profile.knowledge_mode == "all" else "departments"
        )
        return (
            bool(profile.all_departments),
            mode,
            list(profile.knowledge_department_ids or []),
        )
    # Phase-1 fallback: an internal user with no membership rows stays org-wide.
    all_departments = not department_ids
    if all_departments:
        return True, "all", []
    return False, "departments", sorted(department_ids)


def _summary(
    user: User, department_ids: list[UUID], profile: AgentProfile | None
) -> AdminUserProfileSummary:
    all_departments, knowledge_mode, _ = _effective_scope(
        user, department_ids, profile
    )
    return AdminUserProfileSummary(
        all_departments=all_departments,
        knowledge_mode=knowledge_mode,
        suggestion_accept_threshold=(
            float(profile.suggestion_accept_threshold)
            if profile is not None
            else 0.85
        ),
        max_daily_suggestions=(
            profile.max_daily_suggestions if profile is not None else None
        ),
    )


def _admin_user(
    user: User,
    departments: list[AdminUserDepartment],
    profile: AgentProfile | None,
) -> AdminUserRead:
    department_ids = [department.id for department in departments]
    return AdminUserRead(
        id=user.id,
        org_id=user.org_id,
        email=user.email,
        name=user.name,
        locale=user.locale,
        role=user.role,
        active=user.active,
        created_at=user.created_at,
        departments=departments,
        profile=_summary(user, department_ids, profile),
    )


async def _role_base_capabilities(
    db: AsyncSession, *, org_id: UUID, role: str
) -> list[str]:
    """Capabilities the role grants before this user's per-user overrides."""
    defaults = policy.catalog_defaults()
    if role in (policy.OWNER, policy.REQUESTER):
        return defaults.get(role, [])
    preset = await access_repo.get_role_preset(db, org_id=org_id, role=role)
    if preset is None:
        return sorted(policy.expand(policy.AGENT_CAPABILITIES))
    return sorted(policy.expand(frozenset(preset.capabilities)))


async def _profile_response(
    db: AsyncSession, *, org_id: UUID, target: User
) -> AgentProfileRead:
    pairs = await departments_repo.memberships_with_departments(
        db, org_id=org_id, user_ids=[target.id]
    )
    departments = [
        AgentProfileDepartment(
            id=department.id,
            name=department.name,
            is_lead=membership.is_lead,
        )
        for membership, department in pairs
    ]
    membership_ids = [department.id for department in departments]
    profile = await access_repo.get_agent_profile(
        db, org_id=org_id, user_id=target.id
    )
    overrides = {
        row.capability: row.effect
        for row in await access_repo.list_overrides(
            db, org_id=org_id, user_id=target.id
        )
    }
    all_departments, knowledge_mode, knowledge_ids = _effective_scope(
        target, membership_ids, profile
    )
    return AgentProfileRead(
        user_id=target.id,
        org_id=target.org_id,
        email=target.email,
        name=target.name,
        role=target.role,
        active=target.active,
        departments=departments,
        all_departments=all_departments,
        knowledge_mode=knowledge_mode,
        knowledge_department_ids=knowledge_ids,
        overrides=overrides,
        suggestion_accept_threshold=(
            float(profile.suggestion_accept_threshold)
            if profile is not None
            else 0.85
        ),
        max_daily_suggestions=(
            profile.max_daily_suggestions if profile is not None else None
        ),
        notes=profile.notes if profile is not None else "",
        role_capabilities=await _role_base_capabilities(
            db, org_id=org_id, role=target.role
        ),
    )


def _audit_profile_state(
    *,
    role: str,
    department_assignments: dict[UUID, bool],
    all_departments: bool,
    knowledge_mode: str,
    knowledge_department_ids: list[UUID],
    overrides: dict[str, str],
    suggestion_accept_threshold: float,
    max_daily_suggestions: int | None,
    notes: str,
) -> dict[str, Any]:
    """JSON-serialisable view of the profile for the audit before/after diff."""
    return {
        "role": role,
        "departments": [
            {"department_id": str(department_id), "is_lead": bool(is_lead)}
            for department_id, is_lead in sorted(
                department_assignments.items(), key=lambda item: str(item[0])
            )
        ],
        "all_departments": bool(all_departments),
        "knowledge_mode": knowledge_mode,
        "knowledge_department_ids": sorted(
            str(department_id) for department_id in knowledge_department_ids
        ),
        "overrides": dict(sorted(overrides.items())),
        "suggestion_accept_threshold": round(
            float(suggestion_accept_threshold), 3
        ),
        "max_daily_suggestions": max_daily_suggestions,
        "notes": notes,
    }


async def _guard_last_owner(
    db: AsyncSession,
    *,
    org_id: UUID,
    target: User,
    new_role: str,
    new_active: bool,
) -> None:
    """Refuse to demote or deactivate the last active owner (plan §4.2)."""
    if not (target.role == policy.OWNER and target.active):
        return
    if new_role == policy.OWNER and new_active:
        return
    if await users_repo.count_active_owners(db, org_id=org_id) <= 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot demote or deactivate the last active owner",
        )


def _known_department_ids(departments: list[Any]) -> set[UUID]:
    return {row.id for row in departments}


# --------------------------------------------------------------------------- #
# users
# --------------------------------------------------------------------------- #
@router.get("", response_model=AdminUserListResponse)
async def list_users(
    subject: UserAdmin,
    db: DbSession,
    limit: int = Query(default=100, ge=1, le=500),
) -> AdminUserListResponse:
    org_id = subject_org_id(subject)
    users = await users_repo.list_users(db, org_id=org_id, limit=limit)
    user_ids = [user.id for user in users]
    departments = await _departments_by_user(db, org_id=org_id, user_ids=user_ids)
    profiles = {
        profile.user_id: profile
        for profile in await access_repo.list_agent_profiles(
            db, org_id=org_id, user_ids=user_ids
        )
    }
    return AdminUserListResponse(
        items=[
            _admin_user(user, departments.get(user.id, []), profiles.get(user.id))
            for user in users
        ]
    )


@router.post("", response_model=AdminUserRead, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: AdminUserCreate,
    subject: UserAdmin,
    db: DbSession,
) -> AdminUserRead:
    org_id = subject_org_id(subject)
    email = str(payload.email)
    if await users_repo.get_user_by_email(db, org_id=org_id, email=email) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists in the organization",
        )
    try:
        created = await provision_user(
            db,
            org_id=org_id,
            email=email,
            password=payload.password,
            name=payload.name,
            role=payload.role.value,
        )
    except IntegrityError as exc:  # concurrent insert of the same email
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists in the organization",
        ) from exc
    await audit_repo.record(
        db,
        org_id=org_id,
        actor_id=subject.user_id,
        action=audit_repo.USER_CREATED,
        entity="user",
        entity_id=created.id,
        # Never the password: the audit row is history, not a credential store.
        after={"email": created.email, "name": created.name, "role": created.role},
    )
    return _admin_user(created, [], None)


@router.patch("/{user_id}", response_model=AdminUserRead)
async def update_user(
    user_id: UUID,
    payload: AdminUserUpdate,
    subject: UserAdmin,
    db: DbSession,
) -> AdminUserRead:
    org_id = subject_org_id(subject)
    target = await _get_user_or_404(db, org_id=org_id, user_id=user_id)
    changes = payload.model_dump(exclude_unset=True)

    before: dict[str, object] = {}
    after: dict[str, object] = {}

    new_name = changes.get("name")
    if new_name is not None:
        name = str(new_name).strip()
        if not name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Name cannot be empty",
            )
        if name != target.name:
            before["name"] = target.name
            target.name = name
            after["name"] = name

    new_role_obj = changes.get("role")
    new_role = (
        new_role_obj.value
        if new_role_obj is not None
        else target.role
    )
    new_active = (
        bool(changes["active"]) if changes.get("active") is not None else target.active
    )

    if new_role != target.role or new_active != target.active:
        await _guard_last_owner(
            db,
            org_id=org_id,
            target=target,
            new_role=new_role,
            new_active=new_active,
        )

    if new_role != target.role:
        before["role"] = target.role
        target.role = new_role
        after["role"] = new_role
    if new_active != target.active:
        before["active"] = target.active
        target.active = new_active
        after["active"] = new_active

    if after:
        await audit_repo.record(
            db,
            org_id=org_id,
            actor_id=subject.user_id,
            action=audit_repo.USER_UPDATED,
            entity="user",
            entity_id=target.id,
            before=before,
            after=after,
        )
        await db.flush()

    departments = await _departments_by_user(
        db, org_id=org_id, user_ids=[target.id]
    )
    profile = await access_repo.get_agent_profile(
        db, org_id=org_id, user_id=target.id
    )
    return _admin_user(target, departments.get(target.id, []), profile)


# --------------------------------------------------------------------------- #
# merged agent profile
# --------------------------------------------------------------------------- #
@router.get("/{user_id}/profile", response_model=AgentProfileRead)
async def get_user_profile(
    user_id: UUID,
    subject: UserAdmin,
    db: DbSession,
) -> AgentProfileRead:
    org_id = subject_org_id(subject)
    target = await _get_user_or_404(db, org_id=org_id, user_id=user_id)
    return await _profile_response(db, org_id=org_id, target=target)


@router.put("/{user_id}/profile", response_model=AgentProfileRead)
async def update_user_profile(
    user_id: UUID,
    payload: AgentProfileUpdate,
    subject: UserAdmin,
    db: DbSession,
) -> AgentProfileRead:
    """Whole-profile write: role, memberships, scope, overrides, guards, notes.

    Everything is written in the request transaction — any validation failure
    raises before a write happens, and the session rolls back on error.
    """
    org_id = subject_org_id(subject)
    target = await _get_user_or_404(db, org_id=org_id, user_id=user_id)

    # Current effective state (same derivation as GET) for before/after.
    pairs = await departments_repo.memberships_with_departments(
        db, org_id=org_id, user_ids=[target.id]
    )
    current_departments: dict[UUID, bool] = {
        membership.department_id: bool(membership.is_lead)
        for membership, _ in pairs
    }
    profile = await access_repo.get_agent_profile(
        db, org_id=org_id, user_id=target.id
    )
    current_overrides = {
        row.capability: row.effect
        for row in await access_repo.list_overrides(
            db, org_id=org_id, user_id=target.id
        )
    }
    before_all, before_mode, before_knowledge = _effective_scope(
        target, list(current_departments.keys()), profile
    )
    before_state = _audit_profile_state(
        role=target.role,
        department_assignments=current_departments,
        all_departments=before_all,
        knowledge_mode=before_mode,
        knowledge_department_ids=before_knowledge,
        overrides=current_overrides,
        suggestion_accept_threshold=(
            float(profile.suggestion_accept_threshold)
            if profile is not None
            else 0.85
        ),
        max_daily_suggestions=(
            profile.max_daily_suggestions if profile is not None else None
        ),
        notes=profile.notes if profile is not None else "",
    )

    new_role = payload.role.value if payload.role is not None else target.role
    if new_role != target.role:
        await _guard_last_owner(
            db,
            org_id=org_id,
            target=target,
            new_role=new_role,
            new_active=target.active,
        )

    org_departments = await departments_repo.list_departments(
        db, org_id=org_id, include_inactive=True
    )
    known_ids = _known_department_ids(org_departments)

    new_departments: dict[UUID, bool] = {}
    for assignment in payload.departments:
        new_departments[assignment.department_id] = (
            new_departments.get(assignment.department_id, False)
            or assignment.is_lead
        )
    missing_departments = sorted(
        {str(dept_id) for dept_id in new_departments if dept_id not in known_ids}
    )
    if missing_departments:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "message": "Unknown departments",
                "department_ids": missing_departments,
            },
        )

    new_knowledge = sorted(set(payload.knowledge_department_ids))
    missing_knowledge = sorted(
        {str(dept_id) for dept_id in new_knowledge if dept_id not in known_ids}
    )
    if missing_knowledge:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "message": "Unknown departments",
                "department_ids": missing_knowledge,
            },
        )

    if new_role == policy.REQUESTER:
        if payload.overrides:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Overrides do not apply to requesters",
            )
        new_overrides: dict[str, str] = {}
    else:
        try:
            new_overrides = policy.validate_overrides(dict(payload.overrides))
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc

    # Owner is always org-wide and requesters never carry a department scope;
    # normalise the stored row to what the policy actually applies.
    if new_role == policy.OWNER:
        new_all, new_mode, new_knowledge = True, "all", []
    elif new_role == policy.REQUESTER:
        new_all, new_mode, new_knowledge = False, "departments", []
    else:
        new_all = bool(payload.all_departments)
        new_mode = payload.knowledge_mode
        if new_mode == "all":
            new_knowledge = []

    threshold = round(float(payload.suggestion_accept_threshold), 3)
    max_daily = payload.max_daily_suggestions
    notes = payload.notes

    after_state = _audit_profile_state(
        role=new_role,
        department_assignments=new_departments,
        all_departments=new_all,
        knowledge_mode=new_mode,
        knowledge_department_ids=new_knowledge,
        overrides=new_overrides,
        suggestion_accept_threshold=threshold,
        max_daily_suggestions=max_daily,
        notes=notes,
    )
    changed = {
        field for field in after_state if after_state[field] != before_state[field]
    }

    if changed:
        if "role" in changed:
            target.role = new_role
        if "departments" in changed:
            await departments_repo.replace_user_departments(
                db,
                org_id=org_id,
                user_id=target.id,
                assignments=list(new_departments.items()),
            )
        if "overrides" in changed:
            await access_repo.replace_overrides(
                db,
                org_id=org_id,
                user_id=target.id,
                overrides=new_overrides,
                created_by=subject.user_id,
            )
        profile_changed = bool(changed & _PROFILE_FIELDS)
        # Materialise a profile row on the first agent save so the effective
        # scope shown in the UI becomes explicit instead of membership-derived.
        materialise = profile is None and target.role == policy.AGENT
        if profile_changed or materialise:
            await access_repo.upsert_agent_profile(
                db,
                org_id=org_id,
                user_id=target.id,
                all_departments=new_all,
                knowledge_mode=new_mode,
                knowledge_department_ids=new_knowledge,
                suggestion_accept_threshold=threshold,
                max_daily_suggestions=max_daily,
                notes=notes,
                updated_by=subject.user_id,
            )
        await audit_repo.record(
            db,
            org_id=org_id,
            actor_id=subject.user_id,
            action=audit_repo.ACCESS_UPDATED,
            entity="user",
            entity_id=target.id,
            before={field: before_state[field] for field in sorted(changed)},
            after={field: after_state[field] for field in sorted(changed)},
        )
        await db.flush()

    return await _profile_response(db, org_id=org_id, target=target)


# --------------------------------------------------------------------------- #
# preview
# --------------------------------------------------------------------------- #
@router.get("/{user_id}/preview", response_model=UserPreviewResponse)
async def preview_user(
    user_id: UUID,
    subject: UserAdmin,
    db: DbSession,
) -> UserPreviewResponse:
    org_id = subject_org_id(subject)
    target = await _get_user_or_404(db, org_id=org_id, user_id=user_id)
    target_subject = await build_subject(db, target)
    tickets_visible = await access_repo.count_visible_tickets(
        db, org_id=org_id, subject=target_subject
    )
    documents_visible = await access_repo.count_visible_documents(
        db, org_id=org_id, subject=target_subject
    )
    return UserPreviewResponse(
        tickets_visible=tickets_visible,
        documents_visible=documents_visible,
        capabilities=sorted(target_subject.capabilities),
    )
