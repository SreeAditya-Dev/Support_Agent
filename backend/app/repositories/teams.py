"""Team queries — always org-scoped."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import Team
from app.repositories import departments as departments_repo
from app.services.departments import GENERAL_SLUG


async def create_team(
    session: AsyncSession,
    *,
    org_id: UUID,
    name: str,
    description: str = "",
    keywords: list[str] | None = None,
    active: bool = True,
    department_id: UUID | None = None,
) -> Team:
    if department_id is None:
        # Plan §6: General is the default home for new teams. An org created
        # before Phase 1 has one via the 0008 backfill; if none exists yet the
        # team stays org-wide (NULL) rather than failing the insert.
        general = await departments_repo.get_department_by_slug(
            session, org_id=org_id, slug=GENERAL_SLUG
        )
        department_id = general.id if general is not None else None
    team = Team(
        org_id=org_id,
        name=name,
        description=description,
        keywords=keywords or [],
        active=active,
        department_id=department_id,
    )
    session.add(team)
    await session.flush()
    return team


async def get_team(session: AsyncSession, *, org_id: UUID, team_id: UUID) -> Team | None:
    return await session.scalar(select(Team).where(Team.org_id == org_id, Team.id == team_id))


async def get_team_by_name(session: AsyncSession, *, org_id: UUID, name: str) -> Team | None:
    return await session.scalar(
        select(Team).where(Team.org_id == org_id, func.lower(Team.name) == name.strip().lower())
    )


async def list_teams(
    session: AsyncSession,
    *,
    org_id: UUID,
    include_inactive: bool = False,
) -> list[Team]:
    statement = select(Team).where(Team.org_id == org_id).order_by(Team.name)
    if not include_inactive:
        statement = statement.where(Team.active.is_(True))
    return list(await session.scalars(statement))
