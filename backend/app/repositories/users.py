"""Organization + user queries."""

from __future__ import annotations

import unicodedata
from collections.abc import Collection
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import Organization, User


def normalize_email(email: str) -> str:
    return email.strip().lower()


def normalize_slug(value: str) -> str:
    """ASCII, lowercase, hyphenated; "org" when the input has nothing left."""
    ascii_value = (
        unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    )
    chars = [c if c.isalnum() else "-" for c in ascii_value.strip().lower()]
    slug = "-".join(part for part in "".join(chars).split("-") if part)
    return slug[:48] or "org"


async def create_organization(
    session: AsyncSession,
    *,
    name: str,
    slug: str,
) -> Organization:
    org = Organization(name=name, slug=slug)
    session.add(org)
    await session.flush()
    return org


async def get_organization(session: AsyncSession, *, org_id: UUID) -> Organization | None:
    return await session.get(Organization, org_id)


async def slug_exists(session: AsyncSession, *, slug: str) -> bool:
    found = await session.scalar(select(Organization.id).where(Organization.slug == slug))
    return found is not None


async def create_user(
    session: AsyncSession,
    *,
    org_id: UUID,
    email: str,
    password_hash: str,
    name: str = "",
    role: str = "requester",
    locale: str = "en",
) -> User:
    user = User(
        org_id=org_id,
        email=normalize_email(email),
        password_hash=password_hash,
        name=name,
        role=role,
        locale=locale,
    )
    session.add(user)
    await session.flush()
    return user


async def get_user(session: AsyncSession, *, org_id: UUID, user_id: UUID) -> User | None:
    return await session.scalar(select(User).where(User.org_id == org_id, User.id == user_id))


async def get_user_by_email(session: AsyncSession, *, org_id: UUID, email: str) -> User | None:
    return await session.scalar(
        select(User).where(User.org_id == org_id, User.email == normalize_email(email))
    )


async def list_users(session: AsyncSession, *, org_id: UUID, limit: int = 100) -> list[User]:
    result = await session.scalars(
        select(User).where(User.org_id == org_id).order_by(User.created_at.desc()).limit(limit)
    )
    return list(result)


async def count_active_owners(session: AsyncSession, *, org_id: UUID) -> int:
    """Active owner rows in the org — the last-owner guard (plan §4.2)."""
    return int(
        await session.scalar(
            select(func.count())
            .select_from(User)
            .where(
                User.org_id == org_id,
                User.role == "owner",
                User.active.is_(True),
            )
        )
        or 0
    )


async def get_users_by_ids(
    session: AsyncSession, *, org_id: UUID, user_ids: Collection[UUID]
) -> list[User]:
    """The subset of `user_ids` that exists in this org — the membership guard.

    Returns rows rather than a boolean so a caller can name the missing ids and
    report `user.name`/`user.email` without a second query.
    """
    if not user_ids:
        return []
    result = await session.scalars(
        select(User).where(User.org_id == org_id, User.id.in_(list(user_ids)))
    )
    return list(result)


async def find_login_candidates(
    session: AsyncSession,
    *,
    email: str,
) -> list[tuple[User, Organization]]:
    """Cross-org lookup used by `/auth/login` only.

    `users` is unique on `(org_id, email)`, so one email can exist in several
    tenants. The caller disambiguates with `org_slug` when that happens.
    """
    rows = (
        await session.execute(
            select(User, Organization)
            .join(Organization, Organization.id == User.org_id)
            .where(User.email == normalize_email(email))
        )
    ).all()
    return [(row[0], row[1]) for row in rows]
