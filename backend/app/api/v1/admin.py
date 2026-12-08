"""Owner-only admin surface: users and the team taxonomy.

`POST /admin/users` and `GET /admin/users` exist beyond PLAN §8 so an owner can
staff a tenant without direct SQL (the PLAN lists `/admin/teams` and
`/admin/models` only). Both are owner-gated and org-scoped.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, DbSession, require_role
from app.domain.schemas import (
    AdminUserCreate,
    TeamCreate,
    TeamRead,
    TeamUpdate,
    UserListResponse,
    UserRead,
)
from app.repositories import teams as teams_repo
from app.repositories import users as users_repo
from app.services.accounts import provision_user
from app.services.permissions import OWNER

router = APIRouter(prefix="/admin", tags=["admin"])

OwnerOnly = Depends(require_role(OWNER))


# --------------------------------------------------------------------------- #
# users
# --------------------------------------------------------------------------- #
@router.get("/users", response_model=UserListResponse)
async def list_users(
    user: CurrentUser,
    db: DbSession,
    _: object = OwnerOnly,
    limit: int = Query(default=100, ge=1, le=500),
) -> UserListResponse:
    users = await users_repo.list_users(db, org_id=user.org_id, limit=limit)
    return UserListResponse(items=[UserRead.model_validate(u) for u in users])


@router.post("/users", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: AdminUserCreate,
    user: CurrentUser,
    db: DbSession,
    _: object = OwnerOnly,
) -> UserRead:
    email = str(payload.email)
    if await users_repo.get_user_by_email(db, org_id=user.org_id, email=email) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists in the organization",
        )
    try:
        created = await provision_user(
            db,
            org_id=user.org_id,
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
    return UserRead.model_validate(created)


# --------------------------------------------------------------------------- #
# teams
# --------------------------------------------------------------------------- #
@router.get("/teams", response_model=list[TeamRead])
async def list_teams(
    user: CurrentUser,
    db: DbSession,
    _: object = OwnerOnly,
    include_inactive: bool = False,
) -> list[TeamRead]:
    teams = await teams_repo.list_teams(
        db, org_id=user.org_id, include_inactive=include_inactive
    )
    return [TeamRead.model_validate(team) for team in teams]


@router.post("/teams", response_model=TeamRead, status_code=status.HTTP_201_CREATED)
async def create_team(
    payload: TeamCreate,
    user: CurrentUser,
    db: DbSession,
    _: object = OwnerOnly,
) -> TeamRead:
    existing = await teams_repo.get_team_by_name(db, org_id=user.org_id, name=payload.name)
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A team with this name already exists in the organization",
        )
    try:
        team = await teams_repo.create_team(
            db,
            org_id=user.org_id,
            name=payload.name.strip(),
            description=payload.description,
            keywords=payload.keywords,
            active=payload.active,
        )
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A team with this name already exists in the organization",
        ) from exc
    return TeamRead.model_validate(team)


@router.patch("/teams/{team_id}", response_model=TeamRead)
async def update_team(
    team_id: UUID,
    payload: TeamUpdate,
    user: CurrentUser,
    db: DbSession,
    _: object = OwnerOnly,
) -> TeamRead:
    team = await teams_repo.get_team(db, org_id=user.org_id, team_id=team_id)
    if team is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team not found")

    changes = payload.model_dump(exclude_unset=True)
    if "name" in changes and changes["name"] is not None:
        name = str(changes["name"]).strip()
        clash = await teams_repo.get_team_by_name(db, org_id=user.org_id, name=name)
        if clash is not None and clash.id != team.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A team with this name already exists in the organization",
            )
        team.name = name
    if "description" in changes and changes["description"] is not None:
        team.description = str(changes["description"])
    if "keywords" in changes and changes["keywords"] is not None:
        team.keywords = [str(word) for word in changes["keywords"]]
    if "active" in changes and changes["active"] is not None:
        team.active = bool(changes["active"])

    await db.flush()
    return TeamRead.model_validate(team)
