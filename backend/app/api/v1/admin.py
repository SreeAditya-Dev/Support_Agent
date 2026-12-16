"""Owner/admin surface: people, the team taxonomy, and the audit log.

`POST /admin/users` and `GET /admin/users` exist beyond PLAN §8 so an owner can
staff a tenant without direct SQL (the PLAN lists `/admin/teams` and
`/admin/models` only). Every route is capability-gated (`admin:users`,
`admin:routing`, `admin:audit`, all implied by `admin:org`) and org-scoped, and
every mutation writes one `audit_log` row — the log is the only way to answer
"who changed this" after the fact.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError

from app.api.deps import DbSession, require_capability, subject_org_id
from app.domain.schemas import (
    AdminUserCreate,
    AuditLogRead,
    TeamCreate,
    TeamRead,
    TeamUpdate,
    UserListResponse,
    UserRead,
)
from app.repositories import audit as audit_repo
from app.repositories import departments as departments_repo
from app.repositories import teams as teams_repo
from app.repositories import users as users_repo
from app.services import policy
from app.services.accounts import provision_user

router = APIRouter(prefix="/admin", tags=["admin"])

UserAdmin = Annotated[policy.Subject, Depends(require_capability(policy.ADMIN_USERS))]
RoutingAdmin = Annotated[policy.Subject, Depends(require_capability(policy.ADMIN_ROUTING))]
AuditReader = Annotated[policy.Subject, Depends(require_capability(policy.ADMIN_AUDIT))]


async def _require_team_department(
    db: DbSession, org_id: UUID, department_id: UUID | None
) -> None:
    """Reject a team pointing at another tenant's department (or a deleted one)."""
    if department_id is None:
        return
    department = await departments_repo.get_department(
        db, org_id=org_id, department_id=department_id
    )
    if department is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown department"
        )


# --------------------------------------------------------------------------- #
# users
# --------------------------------------------------------------------------- #
@router.get("/users", response_model=UserListResponse)
async def list_users(
    subject: UserAdmin,
    db: DbSession,
    limit: int = Query(default=100, ge=1, le=500),
) -> UserListResponse:
    users = await users_repo.list_users(
        db, org_id=subject_org_id(subject), limit=limit
    )
    return UserListResponse(items=[UserRead.model_validate(u) for u in users])


@router.post("/users", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: AdminUserCreate,
    subject: UserAdmin,
    db: DbSession,
) -> UserRead:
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
    return UserRead.model_validate(created)


# --------------------------------------------------------------------------- #
# teams
# --------------------------------------------------------------------------- #
@router.get("/teams", response_model=list[TeamRead])
async def list_teams(
    subject: RoutingAdmin,
    db: DbSession,
    include_inactive: bool = False,
) -> list[TeamRead]:
    teams = await teams_repo.list_teams(
        db, org_id=subject_org_id(subject), include_inactive=include_inactive
    )
    return [TeamRead.model_validate(team) for team in teams]


@router.post("/teams", response_model=TeamRead, status_code=status.HTTP_201_CREATED)
async def create_team(
    payload: TeamCreate,
    subject: RoutingAdmin,
    db: DbSession,
) -> TeamRead:
    org_id = subject_org_id(subject)
    existing = await teams_repo.get_team_by_name(
        db, org_id=org_id, name=payload.name
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A team with this name already exists in the organization",
        )
    await _require_team_department(db, org_id, payload.department_id)
    try:
        team = await teams_repo.create_team(
            db,
            org_id=org_id,
            name=payload.name.strip(),
            description=payload.description,
            keywords=payload.keywords,
            active=payload.active,
            department_id=payload.department_id,
        )
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A team with this name already exists in the organization",
        ) from exc
    await audit_repo.record(
        db,
        org_id=org_id,
        actor_id=subject.user_id,
        action=audit_repo.TEAM_CREATED,
        entity="team",
        entity_id=team.id,
        after={
            "name": team.name,
            "description": team.description,
            "keywords": list(team.keywords),
            "active": team.active,
            "department_id": str(team.department_id) if team.department_id else None,
        },
    )
    return TeamRead.model_validate(team)


@router.patch("/teams/{team_id}", response_model=TeamRead)
async def update_team(
    team_id: UUID,
    payload: TeamUpdate,
    subject: RoutingAdmin,
    db: DbSession,
) -> TeamRead:
    org_id = subject_org_id(subject)
    team = await teams_repo.get_team(db, org_id=org_id, team_id=team_id)
    if team is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team not found")

    changes = payload.model_dump(exclude_unset=True)
    before: dict[str, object] = {}
    after: dict[str, object] = {}

    if "name" in changes and changes["name"] is not None:
        name = str(changes["name"]).strip()
        clash = await teams_repo.get_team_by_name(db, org_id=org_id, name=name)
        if clash is not None and clash.id != team.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A team with this name already exists in the organization",
            )
        if name != team.name:
            before["name"] = team.name
            team.name = name
            after["name"] = name
    if (
        "description" in changes
        and changes["description"] is not None
        and changes["description"] != team.description
    ):
        before["description"] = team.description
        team.description = str(changes["description"])
        after["description"] = team.description
    if "keywords" in changes and changes["keywords"] is not None:
        keywords = [str(word) for word in changes["keywords"]]
        if keywords != list(team.keywords):
            before["keywords"] = list(team.keywords)
            team.keywords = keywords
            after["keywords"] = keywords
    if (
        "active" in changes
        and changes["active"] is not None
        and bool(changes["active"]) != team.active
    ):
        before["active"] = team.active
        team.active = bool(changes["active"])
        after["active"] = team.active
    if "department_id" in changes:
        department_id = changes["department_id"]
        if department_id != team.department_id:
            await _require_team_department(db, org_id, department_id)
            before["department_id"] = (
                str(team.department_id) if team.department_id else None
            )
            team.department_id = department_id
            after["department_id"] = str(department_id) if department_id else None

    if after:
        await audit_repo.record(
            db,
            org_id=org_id,
            actor_id=subject.user_id,
            action=audit_repo.TEAM_UPDATED,
            entity="team",
            entity_id=team.id,
            before=before,
            after=after,
        )
    await db.flush()
    return TeamRead.model_validate(team)


# --------------------------------------------------------------------------- #
# audit
# --------------------------------------------------------------------------- #
@router.get("/audit", response_model=list[AuditLogRead])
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
