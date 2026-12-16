"""Pure unit tests for the Phase 2 access model in `app.services.policy`.

Covers capability composition (preset + overrides, deny wins), validation of
preset/override payloads, profile scope resolution, and the migration-0009
backfill parity with the code-defined presets. No database is needed.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from uuid import uuid4

import pytest

from app.services import policy

MIGRATION_0009 = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "0009_access_model.py"
)


# --------------------------------------------------------------------------- #
# capability composition
# --------------------------------------------------------------------------- #
def test_owner_always_gets_the_full_catalog() -> None:
    # A stale or reduced owner preset row can never shrink the owner.
    resolved = policy.resolve_capabilities(
        policy.OWNER, preset_capabilities=[policy.TICKET_VIEW]
    )
    assert resolved == frozenset(policy.CAPABILITIES)
    assert policy.ADMIN_ORG in resolved


def test_owner_preset_row_is_ignored_but_non_admin_overrides_apply() -> None:
    resolved = policy.resolve_capabilities(
        policy.OWNER,
        preset_capabilities=[policy.TICKET_VIEW],
        overrides={policy.KB_READ: "deny"},
    )
    assert policy.KB_READ not in resolved
    # The admin umbrella always expands back to every admin capability.
    assert policy.ADMIN_ORG in resolved
    assert policy.ADMIN_ACCESS in resolved
    assert policy.ADMIN_MODELS in resolved


def test_requester_preset_is_fixed_and_overrides_are_ignored() -> None:
    baseline = policy.resolve_capabilities(policy.REQUESTER)
    assert baseline == policy.REQUESTER_CAPABILITIES
    resolved = policy.resolve_capabilities(
        policy.REQUESTER,
        preset_capabilities=[policy.ADMIN_ORG, policy.KB_READ],
        overrides={
            policy.TICKET_VIEW: "grant",
            policy.TICKET_CLOSE: "deny",
            policy.KB_READ: "grant",
        },
    )
    assert resolved == policy.REQUESTER_CAPABILITIES


def test_agent_uses_stored_preset_instead_of_code_defaults() -> None:
    resolved = policy.resolve_capabilities(
        policy.AGENT, preset_capabilities=[policy.TICKET_VIEW, policy.KB_READ]
    )
    assert resolved == frozenset({policy.TICKET_VIEW, policy.KB_READ})


def test_agent_falls_back_to_code_defaults_when_no_preset_row() -> None:
    assert policy.resolve_capabilities(policy.AGENT) == policy.AGENT_CAPABILITIES


def test_overrides_compose_with_agent_preset_and_deny_wins() -> None:
    preset = [policy.TICKET_VIEW, policy.KB_READ, "suggestion:generate"]
    resolved = policy.resolve_capabilities(
        policy.AGENT,
        preset_capabilities=preset,
        overrides={
            "kb:read_restricted": "grant",
            "ticket:close": "grant",
            "suggestion:generate": "deny",
            # A grant on a capability the preset already has stays granted.
            policy.TICKET_VIEW: "grant",
        },
    )
    assert "kb:read_restricted" in resolved
    assert "ticket:close" in resolved
    assert "suggestion:generate" not in resolved
    assert policy.TICKET_VIEW in resolved
    # Preset capabilities not mentioned remain.
    assert policy.KB_READ in resolved


def test_deny_wins_over_a_role_grant_even_with_multiple_rows() -> None:
    resolved = policy.resolve_capabilities(
        policy.AGENT, overrides={policy.KB_INGEST: "deny", policy.KB_READ: "deny"}
    )
    assert policy.KB_INGEST not in resolved
    assert policy.KB_READ not in resolved
    # The rest of the default agent preset is untouched.
    assert policy.TICKET_VIEW in resolved


def test_admin_org_is_never_grantable_to_non_owner() -> None:
    for role in (policy.AGENT, policy.REQUESTER):
        resolved = policy.resolve_capabilities(
            role,
            preset_capabilities=[policy.TICKET_VIEW, policy.ADMIN_ORG],
            overrides={policy.ADMIN_ORG: "grant"},
        )
        assert policy.ADMIN_ORG not in resolved
        assert not any(c.startswith("admin:") for c in resolved)


def test_unknown_role_gets_nothing_and_no_admin_org() -> None:
    resolved = policy.resolve_capabilities(
        "auditor",
        preset_capabilities=[policy.TICKET_VIEW, policy.ADMIN_ORG],
        overrides={policy.KB_READ: "grant"},
    )
    assert resolved == frozenset()


def test_unknown_capabilities_and_effects_are_ignored_defensively() -> None:
    resolved = policy.resolve_capabilities(
        policy.AGENT,
        preset_capabilities=[policy.TICKET_VIEW, policy.KB_READ, "made:up"],
        overrides={
            "made:up": "grant",
            policy.KB_READ: "weird-effect",
        },
    )
    assert "made:up" not in resolved
    assert policy.TICKET_VIEW in resolved
    assert policy.KB_READ in resolved  # preset value kept; odd effect ignored


# --------------------------------------------------------------------------- #
# validation
# --------------------------------------------------------------------------- #
def test_validate_preset_accepts_a_subset_of_the_catalog() -> None:
    validated = policy.validate_preset_update(
        policy.AGENT, [policy.TICKET_VIEW, policy.KB_READ]
    )
    assert validated == frozenset({policy.TICKET_VIEW, policy.KB_READ})
    # Dedupe is harmless.
    assert policy.validate_preset_update(
        policy.AGENT, [policy.TICKET_VIEW, policy.TICKET_VIEW]
    ) == frozenset({policy.TICKET_VIEW})


@pytest.mark.parametrize("role", [policy.OWNER, policy.REQUESTER])
def test_validate_preset_locks_owner_and_requester(role: str) -> None:
    with pytest.raises(ValueError):
        policy.validate_preset_update(role, [policy.TICKET_VIEW])


def test_validate_preset_rejects_unknown_role() -> None:
    with pytest.raises(ValueError, match="Unknown role"):
        policy.validate_preset_update("auditor", [policy.TICKET_VIEW])


def test_validate_preset_rejects_unknown_capability() -> None:
    with pytest.raises(ValueError, match="Unknown capabilities"):
        policy.validate_preset_update(policy.AGENT, [policy.TICKET_VIEW, "ticket:delete_all"])


def test_validate_preset_rejects_admin_org_for_non_owner() -> None:
    with pytest.raises(ValueError, match=policy.ADMIN_ORG):
        policy.validate_preset_update(policy.AGENT, [policy.TICKET_VIEW, policy.ADMIN_ORG])


def test_validate_overrides_accepts_grant_and_deny() -> None:
    assert policy.validate_overrides(
        {policy.KB_READ: "grant", policy.TICKET_CLOSE: "deny"}
    ) == {policy.KB_READ: "grant", policy.TICKET_CLOSE: "deny"}


def test_validate_overrides_rejects_unknown_capability() -> None:
    with pytest.raises(ValueError, match="Unknown capability"):
        policy.validate_overrides({"ticket:delete_all": "grant"})


def test_validate_overrides_rejects_invalid_effect() -> None:
    with pytest.raises(ValueError, match="Invalid override effect"):
        policy.validate_overrides({policy.KB_READ: "allow"})


@pytest.mark.parametrize("effect", ["grant", "deny"])
def test_validate_overrides_rejects_admin_org(effect: str) -> None:
    with pytest.raises(ValueError, match=policy.ADMIN_ORG):
        policy.validate_overrides({policy.ADMIN_ORG: effect})


# --------------------------------------------------------------------------- #
# profile scope
# --------------------------------------------------------------------------- #
def test_agent_profile_scope_is_applied_to_the_subject() -> None:
    member = uuid4()
    knowledge = uuid4()
    subject = policy.subject_for_user(
        policy.AGENT,
        user_id=uuid4(),
        department_ids=frozenset({member}),
        profile=policy.ProfileScope(
            all_departments=False,
            knowledge_mode="departments",
            knowledge_department_ids=frozenset({knowledge}),
        ),
    )
    assert subject.all_departments is False
    assert subject.department_ids == frozenset({member})
    assert subject.knowledge_mode == "departments"
    assert subject.knowledge_department_ids == frozenset({knowledge})


def test_knowledge_mode_all_clears_knowledge_department_ids() -> None:
    subject = policy.subject_for_user(
        policy.AGENT,
        user_id=uuid4(),
        profile=policy.ProfileScope(
            all_departments=False,
            knowledge_mode="all",
            knowledge_department_ids=frozenset({uuid4()}),
        ),
    )
    assert subject.all_departments is False
    assert subject.knowledge_mode == "all"
    assert subject.knowledge_department_ids == frozenset()


def test_owner_profile_never_narrows_owner_scope() -> None:
    subject = policy.subject_for_user(
        policy.OWNER,
        user_id=uuid4(),
        profile=policy.ProfileScope(
            all_departments=False,
            knowledge_mode="departments",
            knowledge_department_ids=frozenset({uuid4()}),
        ),
    )
    assert subject.all_departments is True
    assert subject.knowledge_mode == "all"
    assert subject.knowledge_department_ids == frozenset()


def test_requester_profile_never_widens_requester_scope() -> None:
    subject = policy.subject_for_user(
        policy.REQUESTER,
        user_id=uuid4(),
        profile=policy.ProfileScope(
            all_departments=True,
            knowledge_mode="all",
            knowledge_department_ids=frozenset({uuid4()}),
        ),
    )
    assert subject.all_departments is False
    assert subject.knowledge_mode == "departments"
    assert subject.knowledge_department_ids == frozenset()


def test_subject_for_user_threads_preset_and_overrides() -> None:
    subject = policy.subject_for_user(
        policy.AGENT,
        user_id=uuid4(),
        preset_capabilities=[policy.TICKET_VIEW, policy.KB_READ],
        overrides={policy.KB_READ: "deny", policy.KB_INGEST: "grant"},
    )
    assert subject.capabilities == frozenset({policy.TICKET_VIEW, policy.KB_INGEST})


# --------------------------------------------------------------------------- #
# migration parity (drift guard)
# --------------------------------------------------------------------------- #
def test_migration_0009_default_presets_match_policy_catalog() -> None:
    spec = importlib.util.spec_from_file_location("migration_0009", MIGRATION_0009)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for role in (policy.OWNER, policy.AGENT, policy.REQUESTER):
        assert set(module.DEFAULT_PRESETS[role]) == policy.ROLE_PRESETS[role], role
    assert set(module.RLS_TABLES) == {
        "role_presets",
        "user_permission_overrides",
        "agent_profiles",
    }


def test_catalog_has_access_and_models_management_capabilities() -> None:
    assert policy.ADMIN_ACCESS in policy.CAPABILITIES
    assert policy.ADMIN_MODELS in policy.CAPABILITIES
    assert policy.catalog_defaults()[policy.OWNER] == sorted(policy.CAPABILITIES)
