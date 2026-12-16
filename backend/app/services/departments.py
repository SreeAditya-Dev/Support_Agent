"""Department tree rules — pure functions, no I/O.

The tree is the org's *scope* hierarchy. It is deliberately separate from
`teams`, which stay the Decision call's routing taxonomy: grouping a team under a
department must never change what the router predicts (plan §6).

Only shape rules live here — depth, cycles, slugs and tree assembly. Whether a
parent exists, and whether a department can be deleted, are questions about rows,
so they belong to `app/repositories/departments.py`; the repository hands these
functions the parent map it just read, and gets a decision back.

Scope semantics worth remembering (plan §4.3): membership is **direct**, not
inherited. Being a member of *Support* does not grant *Support / Escalations*;
that keeps "who may see a row" explicit rather than a tree walk that silently
widens every Phase 2 grant. If inheritance is ever wanted, it is added here, once.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from uuid import UUID

MAX_DEPTH = 3

SLUG_FALLBACK = "department"

# Every org is seeded with this root department; new teams default into it.
GENERAL_NAME = "General"
GENERAL_SLUG = "general"


class DepartmentTreeError(ValueError):
    """Base class for tree-shape rejections (mapped to 400/409 by the API)."""


class CycleDetected(DepartmentTreeError):
    """The requested parent is the department itself or one of its descendants."""


class DepthExceeded(DepartmentTreeError):
    """The requested move would put the node deeper than `MAX_DEPTH`."""


class UnknownParent(DepartmentTreeError):
    """The requested parent is not a department of this org."""


@dataclass(frozen=True, slots=True)
class DepartmentRow:
    """The shape `build_tree` needs; keeps this module free of ORM models."""

    id: UUID
    parent_id: UUID | None
    name: str
    slug: str
    description: str = ""
    active: bool = True


@dataclass(frozen=True, slots=True)
class DepartmentNode:
    row: DepartmentRow
    children: tuple[DepartmentNode, ...] = field(default_factory=tuple)

    def descendants(self) -> tuple[DepartmentRow, ...]:
        """Depth-first flattening, used by tests and by the delete guard."""
        found: list[DepartmentRow] = []
        for child in self.children:
            found.append(child.row)
            found.extend(child.descendants())
        return tuple(found)


def slugify(name: str) -> str:
    """URL-safe slug: lowercase alphanumerics joined by single hyphens.

    Non-ASCII letters are dropped rather than transliterated: slugs appear in URLs
    and CSV exports, and a stable ASCII form is worth more than fidelity here.
    An all-punctuation name still produces a usable slug instead of an empty one.
    """
    pieces: list[str] = []
    current: list[str] = []
    for char in name.lower():
        if char.isalnum() and char.isascii():
            current.append(char)
        elif current:
            pieces.append("".join(current))
            current = []
    if current:
        pieces.append("".join(current))
    return "-".join(pieces) or SLUG_FALLBACK


def unique_slug(base: str, taken: Collection[str]) -> str:
    """`base`, or the first free `base-2`, `base-3`, … against the org's slugs.

    Uniqueness is per org in the database, but the candidate is computed here so
    the retry loop is testable without a transaction. Two departments may share a
    name in different branches (the unique index is on the sibling name), so a
    suffix is not a sign of duplicate data.
    """
    if base not in taken:
        return base
    suffix = 2
    while f"{base}-{suffix}" in taken:
        suffix += 1
    return f"{base}-{suffix}"


def depth_of(department_id: UUID | None, parents: Mapping[UUID, UUID | None]) -> int:
    """1 for a root department, 2 for its child, and so on.

    A cycle in stored data would loop forever, so the walk is bounded by the
    number of known nodes and raises `CycleDetected` if it exceeds that.
    """
    if department_id is None:
        return 0
    depth = 0
    seen: set[UUID] = set()
    node: UUID | None = department_id
    while node is not None:
        if node in seen:
            raise CycleDetected(f"cycle in department tree at {node}")
        if node not in parents:
            raise UnknownParent(f"{node} is not a department of this org")
        seen.add(node)
        depth += 1
        if depth > len(parents):
            raise CycleDetected("cycle in department tree")
        node = parents[node]
    return depth


def subtree_height(department_id: UUID, parents: Mapping[UUID, UUID | None]) -> int:
    """Height of the subtree rooted at `department_id` (1 = leaf)."""
    children: dict[UUID | None, list[UUID]] = {}
    for node, parent in parents.items():
        children.setdefault(parent, []).append(node)
    return _height(department_id, children, seen=set())


def _height(node: UUID, children: dict[UUID | None, list[UUID]], seen: set[UUID]) -> int:
    if node in seen:
        raise CycleDetected(f"cycle in department tree at {node}")
    seen.add(node)
    kids = children.get(node, ())
    if not kids:
        return 1
    return 1 + max(_height(child, children, seen) for child in kids)


def validate_parent(
    *,
    department_id: UUID | None,
    parent_id: UUID | None,
    parents: Mapping[UUID, UUID | None],
) -> None:
    """Reject a parent that is unknown, itself, its own descendant, or too deep.

    `department_id` is None when creating: there is no subtree yet, so only the
    parent's own depth matters.
    """
    if parent_id is None:
        if department_id is not None:
            remaining = subtree_height(department_id, parents)
            if remaining > MAX_DEPTH:
                raise DepthExceeded(f"subtree is {remaining} levels deep, limit is {MAX_DEPTH}")
        return

    if parent_id not in parents:
        raise UnknownParent(f"parent {parent_id} is not a department of this org")
    if department_id is not None and parent_id == department_id:
        raise CycleDetected("a department cannot be its own parent")

    if department_id is not None and _is_descendant(
        candidate=parent_id, ancestor=department_id, parents=parents
    ):
        # Checked before depth: moving a node under its descendant also breaks
        # the depth limit, but the cycle is the real problem and must be named.
        raise CycleDetected("cannot move a department under its own descendant")

    parent_depth = depth_of(parent_id, parents)
    if department_id is None:
        if parent_depth + 1 > MAX_DEPTH:
            raise DepthExceeded(f"depth would be {parent_depth + 1}, limit is {MAX_DEPTH}")
        return

    # Moving: everything already below the node comes along, so the new total
    # depth is parent depth + this subtree's height.
    remaining = subtree_height(department_id, parents)
    if parent_depth + remaining > MAX_DEPTH:
        raise DepthExceeded(
            f"depth would be {parent_depth + remaining}, limit is {MAX_DEPTH}"
        )


def _is_descendant(
    *, candidate: UUID, ancestor: UUID, parents: Mapping[UUID, UUID | None]
) -> bool:
    node: UUID | None = candidate
    seen: set[UUID] = set()
    while node is not None:
        if node == ancestor:
            return True
        if node in seen:
            raise CycleDetected("cycle in department tree")
        seen.add(node)
        node = parents.get(node)
    return False


def build_tree(rows: Sequence[DepartmentRow]) -> tuple[DepartmentNode, ...]:
    """Assemble rows into roots, sorted by name at every level.

    A row whose parent is missing (deleted concurrently, or filtered out by
    `active_only`) is promoted to a root rather than dropped — hiding a
    department because its parent is inactive would silently shrink scope, which
    is exactly the failure mode this phase must avoid.
    """
    by_parent: dict[UUID | None, list[DepartmentRow]] = {}
    known = {row.id for row in rows}
    for row in rows:
        parent = row.parent_id if row.parent_id in known else None
        by_parent.setdefault(parent, []).append(row)

    def assemble(parent: UUID | None, seen: frozenset[UUID]) -> tuple[DepartmentNode, ...]:
        nodes: list[DepartmentNode] = []
        for row in sorted(by_parent.get(parent, ()), key=lambda item: item.name.lower()):
            if row.id in seen:
                continue
            nodes.append(
                DepartmentNode(row=row, children=assemble(row.id, seen | {row.id}))
            )
        return tuple(nodes)

    return assemble(None, frozenset())
