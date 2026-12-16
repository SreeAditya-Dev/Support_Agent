"""Department tree — read for internal users, mutate for `admin:departments`.

The tree is the org's **scope** hierarchy and is deliberately separate from `teams`
(routing taxonomy) — see plan §6. Shape rules (depth, cycles, slugs) live in
`app/services/departments.py`; this module resolves the HTTP contract around them.

Two routers, because the read and write surfaces have different audiences:

* `GET /departments` — any internal user, active nodes only. The ticket form and the
  KB upload form both need it, and it exposes no row data a scoped agent cannot see.
* `/admin/departments` — `admin:departments`, includes inactive nodes and the counts
  that block a delete. Every mutation writes one `audit_log` row.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import DbSession, require_capability, subject_org_id
from app.domain.models import Department, User, UserDepartment
from app.domain.schemas import (
    DepartmentCounts,
    DepartmentCreate,
    DepartmentMemberRead,
    DepartmentMembersUpdate,
    DepartmentNode,
    DepartmentRead,
    DepartmentUpdate,
)
from app.repositories import audit as audit_repo
from app.repositories import departments as departments_repo
from app.repositories import users as users_repo
from app.services import departments as tree
from app.services import policy

router = APIRouter(prefix="/departments", tags=["departments"])
admin_router = APIRouter(prefix="/admin/departments", tags=["admin"])

#: Any internal user: `ticket:view` is the marker `subject_for_user` already uses to
#: decide "internal". A requester has no department surface.
InternalUser = Annotated[
    policy.Subject, Depends(require_capability(policy.TICKET_VIEW))
]

#: `admin:org` implies this via `policy.expand`.
DepartmentAdmin = Annotated[
    policy.Subject, Depends(require_capability(policy.ADMIN_DEPARTMENTS))
]

_EMPTY_COUNTS: dict[str, int] = {
    "children": 0,
    "teams": 0,
    "tickets": 0,
    "documents": 0,
    "members": 0,
}


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _shape_error(exc: tree.DepartmentTreeError) -> HTTPException:
    """A requested move that breaks the tree is a client error, not a conflict."""
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


async def _require_department(
    db: DbSession, org_id: UUID, department_id: UUID
) -> Department:
    department = await departments_repo.get_department(
        db, org_id=org_id, department_id=department_id
    )
    if department is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Department not found"
        )
    return department


async def _taken_slugs(db: DbSession, org_id: UUID) -> set[str]:
    rows = await departments_repo.list_departments(db, org_id=org_id, include_inactive=True)
    return {row.slug for row in rows}


def _to_node(
    node: tree.DepartmentNode,
    by_id: dict[UUID, Department],
    counts: dict[UUID, dict[str, int]],
) -> DepartmentNode:
    """Map the pure tree back onto the API schema, recursively.

    `build_tree` returns only the shape, so the fields it does not carry
    (`org_id`, `created_at`, counts) are read from the rows that produced it.
    """
    row = by_id[node.row.id]
    return DepartmentNode(
        id=row.id,
        org_id=row.org_id,
        parent_id=row.parent_id,
        name=row.name,
        slug=row.slug,
        description=row.description,
        active=row.active,
        created_at=row.created_at,
        counts=DepartmentCounts(**counts.get(row.id, _EMPTY_COUNTS)),
        children=[_to_node(child, by_id, counts) for child in node.children],
    )


def _tree_rows(departments: list[Department]) -> list[tree.DepartmentRow]:
    return [
        tree.DepartmentRow(
            id=row.id,
            parent_id=row.parent_id,
            name=row.name,
            slug=row.slug,
            description=row.description,
            active=row.active,
        )
        for row in departments
    ]


def _render_tree(
    departments: list[Department], counts: dict[UUID, dict[str, int]] | None = None
) -> list[DepartmentNode]:
    by_id = {row.id: row for row in departments}
    nodes = tree.build_tree(_tree_rows(departments))
    return [_to_node(node, by_id, counts or {}) for node in nodes]


def _member_rows(
    rows: list[tuple[UserDepartment, User]],
) -> list[DepartmentMemberRead]:
    return [
        DepartmentMemberRead(
            user_id=user.id,
            is_lead=membership.is_lead,
            name=user.name,
            email=user.email,
            role=user.role,
        )
        for membership, user in rows
    ]


# --------------------------------------------------------------------------- #
# read
# --------------------------------------------------------------------------- #
@router.get("", response_model=list[DepartmentNode])
async def list_departments(
    subject: InternalUser,
    db: DbSession,
    include_inactive: bool = False,
) -> list[DepartmentNode]:
    """The org's department tree, active nodes only by default."""
    rows = await departments_repo.list_departments(
        db, org_id=subject_org_id(subject), include_inactive=include_inactive
    )
    return _render_tree(rows)


# --------------------------------------------------------------------------- #
# admin: tree CRUD
# --------------------------------------------------------------------------- #
@admin_router.get("", response_model=list[DepartmentNode])
async def admin_list_departments(
    subject: DepartmentAdmin,
    db: DbSession,
    include_inactive: bool = True,
) -> list[DepartmentNode]:
    """Full tree with per-department reference counts (the admin screen)."""
    org_id = subject_org_id(subject)
    rows = await departments_repo.list_departments(
        db, org_id=org_id, include_inactive=include_inactive
    )
    counts = await departments_repo.reference_counts_by_department(db, org_id=org_id)
    return _render_tree(rows, counts)


@admin_router.post("", response_model=DepartmentRead, status_code=status.HTTP_201_CREATED)
async def create_department(
    payload: DepartmentCreate,
    subject: DepartmentAdmin,
    db: DbSession,
) -> DepartmentRead:
    org_id = subject_org_id(subject)
    name = payload.name.strip()

    clash = await departments_repo.get_department_by_name(
        db, org_id=org_id, parent_id=payload.parent_id, name=name
    )
    if clash is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A department with this name already exists at this level",
        )

    parents = await departments_repo.parents_map(db, org_id=org_id)
    try:
        tree.validate_parent(
            department_id=None, parent_id=payload.parent_id, parents=parents
        )
    except tree.DepartmentTreeError as exc:
        raise _shape_error(exc) from exc

    department = await departments_repo.create_department(
        db,
        org_id=org_id,
        name=name,
        slug=tree.unique_slug(tree.slugify(name), await _taken_slugs(db, org_id)),
        parent_id=payload.parent_id,
        description=payload.description,
        active=payload.active,
    )
    await audit_repo.record(
        db,
        org_id=org_id,
        actor_id=subject.user_id,
        action=audit_repo.DEPARTMENT_CREATED,
        entity="department",
        entity_id=department.id,
        after={
            "name": department.name,
            "slug": department.slug,
            "parent_id": str(department.parent_id) if department.parent_id else None,
            "description": department.description,
            "active": department.active,
        },
    )
    return DepartmentRead.model_validate(department)


@admin_router.patch("/{department_id}", response_model=DepartmentRead)
async def update_department(
    department_id: UUID,
    payload: DepartmentUpdate,
    subject: DepartmentAdmin,
    db: DbSession,
) -> DepartmentRead:
    org_id = subject_org_id(subject)
    department = await _require_department(db, org_id, department_id)

    changes = payload.model_dump(exclude_unset=True)
    before: dict[str, object] = {}
    after: dict[str, object] = {}

    if "parent_id" in changes:
        new_parent = changes.pop("parent_id")
        if new_parent != department.parent_id:
            parents = await departments_repo.parents_map(db, org_id=org_id)
            try:
                tree.validate_parent(
                    department_id=department.id, parent_id=new_parent, parents=parents
                )
            except tree.DepartmentTreeError as exc:
                raise _shape_error(exc) from exc
            before["parent_id"] = (
                str(department.parent_id) if department.parent_id else None
            )
            department.parent_id = new_parent
            after["parent_id"] = str(new_parent) if new_parent else None

    new_name = changes.pop("name", None)
    if new_name is not None:
        name = str(new_name).strip()
        if name != department.name:
            clash = await departments_repo.get_department_by_name(
                db, org_id=org_id, parent_id=department.parent_id, name=name
            )
            if clash is not None and clash.id != department.id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A department with this name already exists at this level",
                )
            before["name"] = department.name
            department.name = name
            after["name"] = name
            before["slug"] = department.slug
            department.slug = tree.unique_slug(
                tree.slugify(name),
                (await _taken_slugs(db, org_id)) - {department.slug},
            )
            after["slug"] = department.slug

    previous = {field: getattr(department, field, None) for field in changes}
    for field in departments_repo.apply_changes(department, changes):
        before[field] = previous[field]
        after[field] = getattr(department, field)

    if after:
        await audit_repo.record(
            db,
            org_id=org_id,
            actor_id=subject.user_id,
            action=audit_repo.DEPARTMENT_UPDATED,
            entity="department",
            entity_id=department.id,
            before=before,
            after=after,
        )
    return DepartmentRead.model_validate(department)


@admin_router.delete("/{department_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_department(
    department_id: UUID,
    subject: DepartmentAdmin,
    db: DbSession,
) -> None:
    """Delete only an unused department; otherwise 409 with the blocking counts.

    Archiving (`PATCH {active: false}`) is the normal path. The FK behaviour for
    tickets/documents is `ON DELETE SET NULL`, so a plain delete would silently
    widen their scope to the whole org — which is why this refuses instead.
    """
    org_id = subject_org_id(subject)
    department = await _require_department(db, org_id, department_id)

    counts = await departments_repo.count_references(
        db, org_id=org_id, department_id=department_id
    )
    blocking = {label: count for label, count in counts.items() if count}
    if blocking:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Department is in use; archive it or move its contents",
                "counts": blocking,
            },
        )

    await departments_repo.delete_department(
        db, org_id=org_id, department_id=department_id
    )
    await audit_repo.record(
        db,
        org_id=org_id,
        actor_id=subject.user_id,
        action=audit_repo.DEPARTMENT_DELETED,
        entity="department",
        entity_id=department_id,
        before={"name": department.name, "slug": department.slug},
    )


# --------------------------------------------------------------------------- #
# admin: membership
# --------------------------------------------------------------------------- #
@admin_router.get("/{department_id}/members", response_model=list[DepartmentMemberRead])
async def list_department_members(
    department_id: UUID,
    subject: DepartmentAdmin,
    db: DbSession,
) -> list[DepartmentMemberRead]:
    org_id = subject_org_id(subject)
    await _require_department(db, org_id, department_id)
    rows = await departments_repo.list_members_with_users(
        db, org_id=org_id, department_id=department_id
    )
    return _member_rows(rows)


@admin_router.put("/{department_id}/members", response_model=list[DepartmentMemberRead])
async def replace_department_members(
    department_id: UUID,
    payload: DepartmentMembersUpdate,
    subject: DepartmentAdmin,
    db: DbSession,
) -> list[DepartmentMemberRead]:
    """Replace the whole membership set — the editor sends the full list.

    Leads must also be members: a lead who cannot see the department's tickets is a
    configuration bug, not a useful state, so it is rejected instead of silently
    downgraded.
    """
    org_id = subject_org_id(subject)
    await _require_department(db, org_id, department_id)

    user_ids = list(dict.fromkeys(member.user_id for member in payload.members))
    lead_ids = {member.user_id for member in payload.members if member.is_lead}
    if not lead_ids <= set(user_ids):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Every lead must also be a member of the department",
        )
    found = await users_repo.get_users_by_ids(db, org_id=org_id, user_ids=user_ids)
    missing = sorted(set(user_ids) - {user.id for user in found})
    if missing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"message": "Unknown users", "user_ids": [str(u) for u in missing]},
        )

    current = await departments_repo.list_memberships(
        db, org_id=org_id, department_id=department_id
    )
    before = {
        "members": sorted(str(row.user_id) for row in current),
        "leads": sorted(str(row.user_id) for row in current if row.is_lead),
    }
    await departments_repo.replace_members(
        db,
        org_id=org_id,
        department_id=department_id,
        user_ids=user_ids,
        lead_ids=lead_ids,
    )
    await audit_repo.record(
        db,
        org_id=org_id,
        actor_id=subject.user_id,
        action=audit_repo.DEPARTMENT_MEMBERS_SET,
        entity="department",
        entity_id=department_id,
        before=before,
        after={
            "members": sorted(str(u) for u in user_ids),
            "leads": sorted(str(u) for u in lead_ids),
        },
    )

    rows = await departments_repo.list_members_with_users(
        db, org_id=org_id, department_id=department_id
    )
    return _member_rows(rows)
