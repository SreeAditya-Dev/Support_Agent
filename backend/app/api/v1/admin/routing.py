"""Routing taxonomy admin: teams CRUD (`/admin/teams`).

Moved from the former single `admin.py` module (plan §9). Behaviour is unchanged.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from sqlalchemy.exc import IntegrityError

from app.api.deps import DbSession, subject_org_id
from app.api.v1.admin.deps import RoutingAdmin
from app.domain.schemas import TeamCreate, TeamRead, TeamUpdate
from app.repositories import audit as audit_repo
from app.repositories import departments as departments_repo
from app.repositories import teams as teams_repo

router = APIRouter(prefix="/teams", tags=["admin"])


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


@router.get("", response_model=list[TeamRead])
async def list_teams(
    subject: RoutingAdmin,
    db: DbSession,
    include_inactive: bool = False,
) -> list[TeamRead]:
    teams = await teams_repo.list_teams(
        db, org_id=subject_org_id(subject), include_inactive=include_inactive
    )
    return [TeamRead.model_validate(team) for team in teams]


@router.post("", response_model=TeamRead, status_code=status.HTTP_201_CREATED)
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


@router.patch("/{team_id}", response_model=TeamRead)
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
