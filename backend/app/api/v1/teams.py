"""Read-only team taxonomy for any authenticated user (agents pick from it)."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import CurrentUser, DbSession
from app.domain.schemas import TeamRead
from app.repositories import teams as teams_repo

router = APIRouter(prefix="/teams", tags=["teams"])


@router.get("", response_model=list[TeamRead])
async def list_active_teams(user: CurrentUser, db: DbSession) -> list[TeamRead]:
    teams = await teams_repo.list_teams(db, org_id=user.org_id, include_inactive=False)
    return [TeamRead.model_validate(team) for team in teams]
