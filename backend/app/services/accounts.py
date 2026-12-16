"""Account bootstrap: organization + first owner, default taxonomy, provisioning."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.domain.models import Organization, User
from app.repositories import access as access_repo
from app.repositories import departments as departments_repo
from app.repositories import teams as teams_repo
from app.repositories import users as users_repo
from app.services.departments import GENERAL_NAME, GENERAL_SLUG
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
            session,
            org_id=org_id,
            name=name,
            description=description,
            department_id=None,  # resolved to General inside create_team once it is seeded
        )
        created.append(name)
    return created


async def seed_general_department(session: AsyncSession, *, org_id: UUID) -> None:
    """Create the org's ``General`` root department (idempotent by slug).

    New teams default into it (see ``teams.create_team``) and the admin tree is
    never empty. Existing tickets/documents stay ``NULL`` (org-wide) — the
    migration backfills the same row for pre-Phase-1 orgs.
    """
    existing = await departments_repo.get_department_by_slug(
        session, org_id=org_id, slug=GENERAL_SLUG
    )
    if existing:
        return
    await departments_repo.create_department(
        session, org_id=org_id, name=GENERAL_NAME, slug=GENERAL_SLUG, parent_id=None
    )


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
    await access_repo.seed_role_presets(session, org_id=org.id, updated_by=owner.id)
    await seed_general_department(session, org_id=org.id)
    await seed_default_teams(session, org_id=org.id)
    # seed_default_teams ran after General existed, so create_team resolved the
    # slug correctly — but those rows were written with department_id=None because
    # create_team's default lookup happened before General existed. Patch now.
    general = await departments_repo.get_department_by_slug(
        session, org_id=org.id, slug=GENERAL_SLUG
    )
    if general is not None:
        for team in await teams_repo.list_teams(
            session, org_id=org.id, include_inactive=True
        ):
            if team.department_id is None:
                team.department_id = general.id
    await session.flush()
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
