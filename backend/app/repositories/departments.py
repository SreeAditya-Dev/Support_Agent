"""Department tree and membership queries — always org-scoped.

Tree *shape* rules live in `app/services/departments.py` (pure); this module is the
only place that reads or writes the rows. Every statement filters `org_id`, so a
caller cannot widen its own scope by passing another tenant's id.

`delete_department` is a plain delete: the API checks `count_references` first and
returns 409, because the FK behaviour here (`ON DELETE RESTRICT` for children,
`SET NULL` for tickets/documents) would otherwise silently rewrite scope.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import (
    Department,
    KbDocument,
    Team,
    Ticket,
    User,
    UserDepartment,
)


# --------------------------------------------------------------------------- #
# reads
# --------------------------------------------------------------------------- #
async def list_departments(
    session: AsyncSession, *, org_id: UUID, include_inactive: bool = False
) -> list[Department]:
    statement = select(Department).where(Department.org_id == org_id)
    if not include_inactive:
        statement = statement.where(Department.active.is_(True))
    return list(await session.scalars(statement.order_by(Department.name)))


async def get_department(
    session: AsyncSession, *, org_id: UUID, department_id: UUID
) -> Department | None:
    return await session.scalar(
        select(Department).where(
            Department.org_id == org_id, Department.id == department_id
        )
    )


async def get_department_by_slug(
    session: AsyncSession, *, org_id: UUID, slug: str
) -> Department | None:
    return await session.scalar(
        select(Department).where(
            Department.org_id == org_id, Department.slug == slug
        )
    )


async def get_department_by_name(
    session: AsyncSession, *, org_id: UUID, parent_id: UUID | None, name: str
) -> Department | None:
    """Case-insensitive sibling lookup — mirrors the unique index in migration 0008."""
    statement = select(Department).where(
        Department.org_id == org_id, func.lower(Department.name) == name.strip().lower()
    )
    if parent_id is None:
        statement = statement.where(Department.parent_id.is_(None))
    else:
        statement = statement.where(Department.parent_id == parent_id)
    return await session.scalar(statement)


async def parents_map(session: AsyncSession, *, org_id: UUID) -> dict[UUID, UUID | None]:
    """`{id: parent_id}` for the whole org — the input to every tree-shape check."""
    rows = await session.execute(
        select(Department.id, Department.parent_id).where(Department.org_id == org_id)
    )
    return {row[0]: row[1] for row in rows.all()}


async def count_references(
    session: AsyncSession, *, org_id: UUID, department_id: UUID
) -> dict[str, int]:
    """Blocking counts for `DELETE /admin/departments/{id}` (plan §6: 409 when used)."""
    counts: dict[str, int] = {}
    for label, statement in (
        (
            "children",
            select(func.count())
            .select_from(Department)
            .where(Department.org_id == org_id, Department.parent_id == department_id),
        ),
        (
            "teams",
            select(func.count())
            .select_from(Team)
            .where(Team.org_id == org_id, Team.department_id == department_id),
        ),
        (
            "tickets",
            select(func.count())
            .select_from(Ticket)
            .where(Ticket.org_id == org_id, Ticket.department_id == department_id),
        ),
        (
            "documents",
            select(func.count())
            .select_from(KbDocument)
            .where(KbDocument.org_id == org_id, KbDocument.department_id == department_id),
        ),
        (
            "members",
            select(func.count())
            .select_from(UserDepartment)
            .where(
                UserDepartment.org_id == org_id,
                UserDepartment.department_id == department_id,
            ),
        ),
    ):
        counts[label] = int(await session.scalar(statement) or 0)
    return counts


async def reference_counts_by_department(
    session: AsyncSession, *, org_id: UUID
) -> dict[UUID, dict[str, int]]:
    """Same counts for every department at once, for the admin tree screen.

    One grouped query per entity rather than N queries per department; the admin
    list is small, but the round-trip count is not.
    """
    totals: dict[UUID, dict[str, int]] = {
        department_id: {"children": 0, "teams": 0, "tickets": 0, "documents": 0, "members": 0}
        for department_id in await session.scalars(
            select(Department.id).where(Department.org_id == org_id)
        )
    }

    grouped: tuple[tuple[str, object, object], ...] = (
        ("children", Department.parent_id, Department.org_id),
        ("teams", Team.department_id, Team.org_id),
        ("tickets", Ticket.department_id, Ticket.org_id),
        ("documents", KbDocument.department_id, KbDocument.org_id),
        ("members", UserDepartment.department_id, UserDepartment.org_id),
    )
    for label, column, org_column in grouped:
        rows = await session.execute(
            select(column, func.count())
            .where(org_column == org_id, column.is_not(None))
            .group_by(column)
        )
        for department_id, count in rows.all():
            bucket = totals.setdefault(
                department_id,
                {"children": 0, "teams": 0, "tickets": 0, "documents": 0, "members": 0},
            )
            bucket[label] = int(count)
    return totals


# --------------------------------------------------------------------------- #
# writes
# --------------------------------------------------------------------------- #
async def create_department(
    session: AsyncSession,
    *,
    org_id: UUID,
    name: str,
    slug: str,
    parent_id: UUID | None,
    description: str = "",
    active: bool = True,
) -> Department:
    department = Department(
        org_id=org_id,
        name=name.strip(),
        slug=slug,
        parent_id=parent_id,
        description=description,
        active=active,
    )
    session.add(department)
    await session.flush()
    return department


async def delete_department(
    session: AsyncSession, *, org_id: UUID, department_id: UUID
) -> bool:
    result = await session.execute(
        delete(Department).where(
            Department.org_id == org_id, Department.id == department_id
        )
    )
    return bool(getattr(result, "rowcount", 0))


def apply_changes(department: Department, changes: Mapping[str, object]) -> set[str]:
    """Assign the provided fields; return the names actually changed.

    Returns names, not values, so the audit row can record a small `before`/`after`
    diff instead of whole rows. Unknown keys are ignored by construction (the
    schema has already rejected them) and `None` means "not provided", matching
    every other PATCH in this codebase.
    """
    changed: set[str] = set()
    for field, value in changes.items():
        if value is None or getattr(department, field, None) == value:
            continue
        setattr(department, field, value)
        changed.add(field)
    return changed


async def list_members_with_users(
    session: AsyncSession, *, org_id: UUID, department_id: UUID
) -> list[tuple[UserDepartment, User]]:
    """Members plus the identity fields the admin screen renders."""
    rows = await session.execute(
        select(UserDepartment, User)
        .join(User, User.id == UserDepartment.user_id)
        .where(
            UserDepartment.org_id == org_id,
            UserDepartment.department_id == department_id,
            User.org_id == org_id,
        )
        .order_by(User.name, User.email)
    )
    return [(membership, user) for membership, user in rows.all()]


# --------------------------------------------------------------------------- #
# membership
# --------------------------------------------------------------------------- #
async def list_memberships(
    session: AsyncSession, *, org_id: UUID, department_id: UUID
) -> list[UserDepartment]:
    return list(
        await session.scalars(
            select(UserDepartment)
            .where(
                UserDepartment.org_id == org_id,
                UserDepartment.department_id == department_id,
            )
            .order_by(UserDepartment.user_id)
        )
    )


async def memberships_for_user(
    session: AsyncSession, *, org_id: UUID, user_id: UUID
) -> list[UserDepartment]:
    """The scope half of a `Subject` — one query per request, no caching."""
    return list(
        await session.scalars(
            select(UserDepartment).where(
                UserDepartment.org_id == org_id, UserDepartment.user_id == user_id
            )
        )
    )


async def memberships_for_departments(
    session: AsyncSession, *, org_id: UUID, department_ids: Sequence[UUID]
) -> list[UserDepartment]:
    if not department_ids:
        return []
    return list(
        await session.scalars(
            select(UserDepartment).where(
                UserDepartment.org_id == org_id,
                UserDepartment.department_id.in_(list(department_ids)),
            )
        )
    )


async def replace_members(
    session: AsyncSession,
    *,
    org_id: UUID,
    department_id: UUID,
    user_ids: Iterable[UUID],
    lead_ids: Iterable[UUID] = (),
) -> int:
    """Replace the whole membership set. Leads must be members; callers validate."""
    members = list(dict.fromkeys(user_ids))
    leads = {user_id for user_id in lead_ids if user_id in set(members)}
    await session.execute(
        delete(UserDepartment).where(
            UserDepartment.org_id == org_id,
            UserDepartment.department_id == department_id,
        )
    )
    session.add_all(
        [
            UserDepartment(
                org_id=org_id,
                user_id=user_id,
                department_id=department_id,
                is_lead=user_id in leads,
            )
            for user_id in members
        ]
    )
    await session.flush()
    return len(members)


async def replace_user_departments(
    session: AsyncSession,
    *,
    org_id: UUID,
    user_id: UUID,
    assignments: Iterable[tuple[UUID, bool]],
) -> int:
    """Replace one user's whole membership set (People → Profile tab save)."""
    rows = list(dict.fromkeys(assignments))
    await session.execute(
        delete(UserDepartment).where(
            UserDepartment.org_id == org_id,
            UserDepartment.user_id == user_id,
        )
    )
    session.add_all(
        [
            UserDepartment(
                org_id=org_id,
                user_id=user_id,
                department_id=department_id,
                is_lead=bool(is_lead),
            )
            for department_id, is_lead in rows
        ]
    )
    await session.flush()
    return len(rows)


async def memberships_with_departments(
    session: AsyncSession,
    *,
    org_id: UUID,
    user_ids: Sequence[UUID] | None = None,
) -> list[tuple[UserDepartment, Department]]:
    """All memberships (optionally for a subset of users) joined to their names."""
    statement = (
        select(UserDepartment, Department)
        .join(Department, Department.id == UserDepartment.department_id)
        .where(
            UserDepartment.org_id == org_id,
            Department.org_id == org_id,
        )
        .order_by(Department.name)
    )
    if user_ids is not None:
        if not user_ids:
            return []
        statement = statement.where(UserDepartment.user_id.in_(list(user_ids)))
    rows = await session.execute(statement)
    return [(membership, department) for membership, department in rows.all()]
