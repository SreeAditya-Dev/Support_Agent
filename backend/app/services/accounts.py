"""Account bootstrap: organization + first owner, default taxonomy, provisioning."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.domain.models import Organization, User
from app.repositories import teams as teams_repo
from app.repositories import users as users_repo
from app.services.permissions import OWNER
from app.services.routing import DEFAULT_TEAMS


async def unique_slug(session: AsyncSession, *, base: str) -> str:
    """Slugify `base`, appending `-2`, `-3`, … until it is free."""
    slug = users_repo.normalize_slug(base)
    if not await users_repo.slug_exists(session, slug=slug):
        return slug
    for suffix in range(2, 20):
        candidate = f"{slug}-{suffix}"
        if not await users_repo.slug_exists(session, slug=candidate):
            return candidate
    return f"{slug}-{uuid4().hex[:8]}"


async def seed_default_teams(session: AsyncSession, *, org_id: UUID) -> list[str]:
    """Create PLAN §5.1's taxonomy for a new org. Idempotent per name."""
    existing = {
        team.name.strip().lower()
        for team in await teams_repo.list_teams(session, org_id=org_id, include_inactive=True)
    }
    created: list[str] = []
    for name, description in DEFAULT_TEAMS.items():
        if name.lower() in existing:
            continue
        await teams_repo.create_team(
            session, org_id=org_id, name=name, description=description
        )
        created.append(name)
    return created


async def create_org_with_owner(
    session: AsyncSession,
    *,
    org_name: str,
    email: str,
    password: str,
    name: str = "",
) -> tuple[Organization, User]:
    slug = await unique_slug(session, base=org_name)
    org = await users_repo.create_organization(session, name=org_name.strip(), slug=slug)
    owner = await users_repo.create_user(
        session,
        org_id=org.id,
        email=email,
        password_hash=hash_password(password),
        name=name.strip() or email.split("@")[0],
        role=OWNER,
    )
    await seed_default_teams(session, org_id=org.id)
    return org, owner


async def provision_user(
    session: AsyncSession,
    *,
    org_id: UUID,
    email: str,
    password: str,
    name: str,
    role: str,
) -> User:
    return await users_repo.create_user(
        session,
        org_id=org_id,
        email=email,
        password_hash=hash_password(password),
        name=name.strip() or email.split("@")[0],
        role=role,
    )
