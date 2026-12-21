# ADR 0010: Capabilities + scope instead of three hardcoded roles

## Status

Accepted (implemented in Phases 0–2 of `docs/plans/rbac-abac-admin-console.md`;
migration 0009; `app/services/policy.py`)

## Context

Authorization was three role strings (`owner`/`agent`/`requester`) compared inline
at each route (`require_role`, `OwnerOnly`, `InternalUser`). That answered "which
role are you" but not the two questions the product actually asks:

- *May this person do this action at all?* — different orgs want different splits;
  one agent should be able to ingest knowledge while another may not.
- *May they do it to **this row**?* — an agent in Billing should not read Security's
  tickets or retrieve Security's documents.

Role strings also leaked into the UI, which re-implemented the same `role === "owner"`
checks and drifted from the API.

Options considered:

1. **More roles.** A fourth and fifth role per customer request; combinatorial and
   never the right cut.
2. **Capabilities only (RBAC).** Fixes "which action", leaves "which rows" to
   ad-hoc repository filters — which is where leaks live.
3. **Capabilities + attribute scope (RBAC + ABAC)**, decided in one pure module and
   pushed into SQL for list/retrieval paths.

## Decision

Option 3.

- `app/services/policy.py` is the single decision point. It imports nothing from the
  app — no FastAPI, SQLAlchemy, Pydantic or I/O — so every rule is exhaustively unit
  testable and identical in the API, the retrieval path, and the UI contract.
- **Capabilities are code-defined** (`CAPABILITIES`), grouped for the admin editor.
  Owners toggle grants; they never invent capability names. `admin:org` expands to
  every `admin:*` capability through `expand`, and is neither grantable nor deniable.
- **Grants come from the database per request**: the org's stored `role_presets` plus
  `user_permission_overrides`, where **deny wins**. The JWT carries identity only, so a
  permission change applies on the user's very next request without re-issuing a token.
- **Scope is attributes**, not a role: `agent_profiles` (`all_departments`,
  `knowledge_mode`, `kb:read_restricted`) plus `user_departments` membership.
  Membership is **direct, not inherited** (see ADR 0011).
- Resource predicates (`can_view_ticket`, `can_read_document`, `can_write_document`,
  `in_department_scope`) take **primitive attributes** — ids and classifications —
  never ORM rows, so the policy never learns the database's shape.
- Routes gate with `require_capability("admin:models")`; the same `Subject` is reused
  by repositories to build SQL `WHERE` clauses, so scope is applied *before* ranking
  rather than filtered after.
- `/me`, `login` and `register` return the resolved `capabilities` + `scope`; the
  frontend renders from that list (`<Can>`, `RequireCapability`, capability-driven
  nav) and never re-derives permissions from the role string.

## Exceptions and consequences

- Requesters are **not configurable**: their preset is fixed and overrides are refused.
  Their access is ownership-based (`ticket:view_own`), which is not expressible as a
  toggle.
- The owner preset is immutable and `admin:org` is never grantable or deniable; with the
  last-owner guard (an org's final active owner cannot be demoted or deactivated) this is
  the lockout defence. `POST /admin/roles/reset` restores code defaults.
- Three decision points must agree: the policy module, the SQL filters, and the UI. The
  SQL filters are the one that can leak, so they are covered by DB-gated isolation tests
  rather than by the policy unit tests.
- `app/services/permissions.py` survives only as a delegation shim with a parity test, so
  the old call sites keep working and cannot silently disagree with the policy.
- No runtime custom roles. A fourth preset is a later feature, not a config knob.

## Verification

- `tests/test_policy.py`, `tests/test_access_policy.py`: capability matrix per role,
  `admin:org` expansion, unknown capability denied, scope predicates, deny-wins
  composition, shim parity.
- `tests/test_access_db.py` (`RUN_DB_TESTS=1`): owner immutability, last-owner guard,
  overrides applied on the agent's next request, preview counts matching scoped queries.
- `tests/test_route_audit.py`: every `/admin/*` route carries a `require_capability`
  dependency and resolves a user.
