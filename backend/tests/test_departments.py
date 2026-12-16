"""Unit tests for the department tree rules (Phase 1, plan §6).

The tree service is pure — no database, no HTTP — so cycle/depth/slug rules are
exhaustive here. HTTP-level behaviour (409 on referenced delete, scope 404s,
audit rows) lives in the DB-gated tests in `test_departments_db.py`.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.services import departments as tree

ROOT = uuid4()
CHILD = uuid4()
GRANDCHILD = uuid4()
OUTSIDER = uuid4()


def three_level_parents() -> dict:
    return {ROOT: None, CHILD: ROOT, GRANDCHILD: CHILD}


def row(department_id, parent_id=None, name="Dept"):
    return tree.DepartmentRow(id=department_id, parent_id=parent_id, name=name, slug="dept")


# --------------------------------------------------------------------------- #
# slugs
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Support", "support"),
        ("Support / Escalations", "support-escalations"),
        ("HR & People", "hr-people"),
        ("  Spaced   Out  ", "spaced-out"),
        ("123 Go", "123-go"),
        ("snake_case_name", "snake-case-name"),
        ("!!!", "department"),
        ("", "department"),
    ],
)
def test_slugify(name: str, expected: str) -> None:
    assert tree.slugify(name) == expected


def test_unique_slug_suffixes_until_free() -> None:
    assert tree.unique_slug("support", set()) == "support"
    assert tree.unique_slug("support", {"support"}) == "support-2"
    assert tree.unique_slug("support", {"support", "support-2", "support-3"}) == "support-4"


# --------------------------------------------------------------------------- #
# depth / cycles
# --------------------------------------------------------------------------- #
def test_depth_of_roots_and_descendants() -> None:
    parents = three_level_parents()
    assert tree.depth_of(None, parents) == 0
    assert tree.depth_of(ROOT, parents) == 1
    assert tree.depth_of(CHILD, parents) == 2
    assert tree.depth_of(GRANDCHILD, parents) == 3


def test_depth_of_unknown_department_raises() -> None:
    with pytest.raises(tree.UnknownParent):
        tree.depth_of(OUTSIDER, three_level_parents())


def test_depth_of_stored_cycle_raises_instead_of_looping() -> None:
    parents = {ROOT: CHILD, CHILD: ROOT}
    with pytest.raises(tree.CycleDetected):
        tree.depth_of(ROOT, parents)


def test_subtree_height() -> None:
    parents = three_level_parents()
    assert tree.subtree_height(GRANDCHILD, parents) == 1
    assert tree.subtree_height(CHILD, parents) == 2
    assert tree.subtree_height(ROOT, parents) == 3


def test_create_at_root_and_under_parent_is_allowed() -> None:
    parents = three_level_parents()
    tree.validate_parent(department_id=None, parent_id=None, parents=parents)
    tree.validate_parent(department_id=None, parent_id=CHILD, parents=parents)


def test_create_beyond_max_depth_is_rejected() -> None:
    with pytest.raises(tree.DepthExceeded):
        tree.validate_parent(
            department_id=None, parent_id=GRANDCHILD, parents=three_level_parents()
        )


def test_create_under_unknown_parent_is_rejected() -> None:
    with pytest.raises(tree.UnknownParent):
        tree.validate_parent(department_id=None, parent_id=OUTSIDER, parents={ROOT: None})


def test_move_to_root_and_to_shallower_parent_is_allowed() -> None:
    parents = three_level_parents()
    tree.validate_parent(department_id=GRANDCHILD, parent_id=None, parents=parents)
    tree.validate_parent(department_id=GRANDCHILD, parent_id=ROOT, parents=parents)


def test_move_under_itself_is_a_cycle() -> None:
    with pytest.raises(tree.CycleDetected):
        tree.validate_parent(
            department_id=CHILD, parent_id=CHILD, parents=three_level_parents()
        )


def test_move_under_own_descendant_is_a_cycle_not_a_depth_error() -> None:
    # ROOT's subtree is 3 high and CHILD is 2 deep, so a depth-first check would
    # report DepthExceeded (2 + 3 > 3) and mask the actual problem: the cycle.
    with pytest.raises(tree.CycleDetected):
        tree.validate_parent(
            department_id=ROOT, parent_id=CHILD, parents=three_level_parents()
        )


def test_move_subtree_too_deep_is_rejected() -> None:
    # CHILD carries GRANDCHILD (height 2); parking it under another depth-2 node
    # would land GRANDCHILD at depth 4.
    other_root, other_child = uuid4(), uuid4()
    parents = {**three_level_parents(), other_root: None, other_child: other_root}
    with pytest.raises(tree.DepthExceeded):
        tree.validate_parent(department_id=CHILD, parent_id=other_child, parents=parents)


# --------------------------------------------------------------------------- #
# tree assembly
# --------------------------------------------------------------------------- #
def test_build_tree_nests_and_sorts_by_name() -> None:
    beta, alpha = uuid4(), uuid4()
    nodes = tree.build_tree(
        [
            row(beta, ROOT, name="Beta"),
            row(ROOT, None, name="Root"),
            row(alpha, ROOT, name="alpha"),
        ]
    )
    assert [node.row.id for node in nodes] == [ROOT]
    assert [child.row.name for child in nodes[0].children] == ["alpha", "Beta"]
    assert {desc.id for desc in nodes[0].descendants()} == {beta, alpha}


def test_build_tree_promotes_orphans_to_roots() -> None:
    # A row whose parent is not in the set (inactive parent filtered out, or a
    # concurrent delete) must surface at the top level, never vanish.
    orphan = uuid4()
    nodes = tree.build_tree([row(orphan, parent_id=OUTSIDER, name="Orphan")])
    assert [node.row.id for node in nodes] == [orphan]
