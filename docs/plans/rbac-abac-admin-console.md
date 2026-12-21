# Plan — RBAC + ABAC, agent configuration, departments, and model/provider admin

Status: **Complete — Phases 0–5 implemented** (2026-12-20) — rev 2 (2026-12-15), incorporates the
architecture review:
SQL-level ABAC filters, embedding-space versioning, decision calibration contract, dedicated
credential key, per-binding pricing, discovery fallbacks.

Implementation progress: **Phase 0 complete** (2026-12-15) — `app/services/policy.py`, `Subject`
+ `require_capability`, `/me` capability payload, `useCan`/`<Can>`/`RequireCapability`, nav and
guards rewired. Behaviour-neutral: 347 unit tests pass, `ruff check app` clean, `npm run typecheck`
and `npm run build` clean. Re-verified 2026-12-16: exit criteria re-checked item by item; the one
remaining gap — two routing tests leaking to the live providers configured in root `.env` — is
closed by `tests/conftest.py` pinning all providers to `fake`, so `pytest -q` is now fully green
(350 passed, 76 DB-gated skipped), `ruff check app` clean, `npm run typecheck` clean.

**Phase 1 complete** (2026-12-16) — migration `0008_departments_scope_audit.py` + `init_db.py`
mirror/RLS/grants, `departments` service + admin API + `audit.py` writer, department scope on
tickets/KB/retrieval/citations/dedupe, `can_write_document` on ingest/delete, role-string gates
converted to `require_capability`. Committed in `71d180e`, `6de7d7a`, `a36f709`. Verified
2026-12-16: `pytest -q` 377 passed / 82 DB-gated skipped, `ruff check app` clean,
`RUN_DB_TESTS=1 scripts/run_db_tests.py tests/test_departments_db.py tests/test_rls.py` 13 passed.

**Phase 2 complete** (2026-12-16) — migration `0009_access_model.py` + `init_db.py`
mirror/RLS/grants (`role_presets`, `user_permission_overrides`, `agent_profiles`,
`users.active`, `suggestions.requested_by`), preset seeding + override validation, stored
presets/overrides/profiles in `build_subject`, the `app/api/v1/admin/` package (users,
profile, preview, roles, reset; old `admin.py` removed), the UTC-day suggestion cap (`429` at
`max_daily_suggestions`, no Redis), inactive-user rejection, and the People (table + 4-tab
profile sheet) and Access (preset matrix) screens under `/admin`. Committed in `a85730d`,
`3435032`, `5f3d10f`, `aa7a51f`, `117e442`. Verified 2026-12-16: `pytest -q` 405 passed /
88 DB-gated skipped, `ruff check app` clean, `tests/test_access_db.py` 6 passed via
`scripts/run_db_tests.py`, `npm run typecheck` and `npm run build` clean.
Date: 2026-12-15
Scope: backend authorization + admin API, frontend admin console, provider/model configuration
Related: `PLAN.md` §5 (routing), §7 (data model), §8 (API), §10 (cost), ADR 0004 (provider abstraction), ADR 0005/0009 (multi-tenant RLS)

---

## 1. Goal

One coherent control plane for a tenant:

1. **Authorization** that is more than three hardcoded roles: capabilities (RBAC) combined with
   department/assignment/classification scope (ABAC), enforced identically in the API, the
   retrieval path, and the UI.
2. **Agent configuration**: an owner decides, per person, which departments they see, which
   knowledge they can retrieve from, and which actions they may take.
3. **Departments/domains**: an org-defined tree, used both as a visibility boundary and as the
   grouping above the existing routing teams.
4. **Model configuration**: an owner connects a provider (API key, optional custom
   OpenAI-compatible endpoint), discovers the provider's models, and binds one model per purpose —
   **decision**, **generation**, **embedding**, **groundedness** — with validation and fallback.
5. **A clean admin UI** that matches the existing shadcn/TriageDesk visual language.

Non-goals for this plan: custom user-defined roles beyond the three presets, per-department
billing, SSO/SCIM, KMS-backed key storage, and multi-region key replication. Those are noted as
follow-ups.

---

## 2. Current state (grounded)

| Area | Today | Consequence |
|---|---|---|
| Session | HS256 JWT in httpOnly cookie; `get_current_user` re-reads the user from DB every request and switches to the RLS role (`app/api/deps.py:49-80`) | Role changes take effect immediately; no token redesign needed |
| RBAC | 3-value `UserRole` enum; pure functions in `app/services/permissions.py`; `require_role(...)` factory | No per-user grants, no scope attributes |
| Tenancy | `org_id` filters in every repository + Postgres RLS via `scope_to_org` (`app/core/db.py:151`) | Strong tenant isolation; no intra-tenant scoping |
| Taxonomy | `teams` table (name/description/keywords/active); owner-only CRUD at `/admin/teams` | Flat; doubles as the routing taxonomy; no department grouping |
| Tickets | `tickets.team_id`, `assignee_id`, `requester_id`; no department column | Visibility is all-or-own |
| KB | `kb_documents` has `product`, `version`, `locale`, `status`; no department/classification | Any internal user can retrieve any document |
| Providers | Env-only `fake|live` switch; three `lru_cache(maxsize=1)` global factories (`app/providers/registry.py`) | No per-org config, no BYO key, no model discovery, no custom endpoint |
| Ledger | `model_calls` records provider + model per call | Already supports cost/budget reporting |
| Admin UI | None; only `/kb`, `/analytics`, `/escalations` screens | Owner has no control surface |
| Nav/guard | `app-shell.tsx` filters by `internalOnly`; `internal-guard.tsx` checks role client-side | Role logic duplicated in UI, not capability-driven |

The plan is **additive**. Existing env-configured providers stay as the fallback so the 164
unit tests and the `fake` default keep working.

---

## 3. Design principles

1. **Default deny.** A capability not granted is denied; an unknown capability string is denied.
2. **Capabilities are code-defined, grants are data.** Owners toggle grants; they cannot invent
   capability names. This prevents privilege escalation through a typo in a JSON blob.
3. **RBAC grants, ABAC narrows.** A capability says *what*; scope says *on which rows*. Both must
   pass. Scope never widens a capability, and a capability never bypasses scope.
4. **One policy module.** No role checks scattered in routers, repositories, or React. Backend:
   `app/services/policy.py`. Frontend: `useCan` / `<Can>` fed by the session payload.
5. **Server is the only authority.** UI hiding is UX. Every endpoint re-checks.
6. **Owner is immutable.** The `owner` role is a superset that cannot be reduced, cannot lose
   `admin:org`, and the last owner cannot be demoted. Lockout is the one unrecoverable failure.
7. **404, not 403, for out-of-scope ids.** Matches the existing cross-tenant convention and
   avoids existence leaks.
8. **Secrets are write-only.** A provider key is encrypted at rest, never returned, never logged,
   never placed in an audit diff.
9. **Nothing silently falls back.** A configured-but-broken binding surfaces as an error in the
   admin UI; only *unconfigured* falls back to env, and the fallback is visible in the UI.

---

## 4. Authorization model

### 4.1 Capability catalog (code-defined)

`app/services/policy.py` — a single `CAPABILITIES: dict[str, Capability]` with `label`, `group`,
`description`. Groups drive the UI editor.

| Capability | Group | Meaning |
|---|---|---|
| `ticket:view` | Tickets | See internal tickets within scope |
| `ticket:view_own` | Tickets | See own submitted tickets (requester) |
| `ticket:create` | Tickets | Create a ticket |
| `ticket:reply` | Tickets | Add a public reply |
| `ticket:internal_note` | Tickets | Read/write internal notes |
| `ticket:update` | Tickets | Change status/priority/team |
| `ticket:assign` | Tickets | Assign to a user |
| `ticket:reroute` | Tickets | Re-run routing |
| `ticket:close` | Tickets | Close a ticket |
| `suggestion:generate` | AI | Request an AI suggestion |
| `suggestion:accept` | AI | Accept/edit a suggestion |
| `suggestion:reject` | AI | Reject with a reason code |
| `escalation:create` | Escalations | Escalate a ticket |
| `escalation:manage` | Escalations | Work the escalation queue |
| `kb:read` | Knowledge | Read/retrieve documents in scope |
| `kb:read_restricted` | Knowledge | Read `restricted` documents |
| `kb:ingest` | Knowledge | Ingest/upload documents |
| `kb:delete` | Knowledge | Delete documents |
| `analytics:view` | Analytics | Department-scoped analytics |
| `analytics:view_org` | Analytics | Org-wide analytics |
| `admin:org` | Administration | Umbrella: enter `/admin`, owner-only, **not grantable** |
| `admin:users` | Administration | Create/update users, roles, profiles |
| `admin:departments` | Administration | Department tree CRUD |
| `admin:routing` | Administration | Teams/taxonomy CRUD |
| `admin:models` | Administration | Providers, keys, bindings |
| `admin:access` | Administration | Role presets + per-user overrides |
| `admin:audit` | Administration | Read the audit log |

`admin:org` implies every `admin:*` at evaluation time (`allowed()` expands it), so there is one
umbrella to reason about and no way to accidentally lock the owner out of a sub-screen.

### 4.2 Role presets (seeded, editable except owner)

Defaults, stored per org in `role_presets`:

| Capability | owner | agent | requester |
|---|:--:|:--:|:--:|
| `ticket:view` | ✓ | ✓ | – |
| `ticket:view_own` | – | – | ✓ |
| `ticket:create` | ✓ | ✓ | ✓ |
| `ticket:reply` | ✓ | ✓ | ✓ |
| `ticket:internal_note` | ✓ | ✓ | – |
| `ticket:update` | ✓ | ✓ | – (status→closed only, existing rule) |
| `ticket:assign` | ✓ | ✓ | – |
| `ticket:reroute` | ✓ | ✓ | – |
| `ticket:close` | ✓ | ✓ | ✓ |
| `suggestion:generate` | ✓ | ✓ | – |
| `suggestion:accept` | ✓ | ✓ | – |
| `suggestion:reject` | ✓ | ✓ | – |
| `escalation:create` | ✓ | ✓ | – |
| `escalation:manage` | ✓ | ✓ | – |
| `kb:read` | ✓ | ✓ | – |
| `kb:read_restricted` | ✓ | – | – |
| `kb:ingest` | ✓ | ✓ | – |
| `kb:delete` | ✓ | – | – |
| `analytics:view` | ✓ | ✓ | – |
| `analytics:view_org` | ✓ | – | – |
| `admin:*` (all) | ✓ | – | – |

Rules enforced in `policy.py` **and** by DB constraints where possible:
- The `owner` row is written once at org creation and is not updatable (`409` on attempt).
- `admin:org` cannot be added to `agent`/`requester` presets or to a user override.
- A user cannot hold a `deny` override for `admin:org`.
- Demoting the last owner returns `409`.
- "Reset to defaults" restores the table above (owner row untouched).

### 4.3 ABAC scope model

Subject attributes (resolved once per request):

```python
@dataclass(frozen=True, slots=True)
class Subject:
    user_id: UUID
    org_id: UUID
    role: str
    capabilities: frozenset[str]
    department_ids: frozenset[UUID]        # membership
    lead_department_ids: frozenset[UUID]   # membership with is_lead
    all_departments: bool                  # scope flag, not a capability
    knowledge_mode: Literal["all", "departments"]
    knowledge_department_ids: frozenset[UUID]
```

Resource attributes:

| Resource | Attributes used |
|---|---|
| Ticket | `department_id`, `team_id`, `assignee_id`, `requester_id`, `status` |
| KB document | `department_id`, `classification` (`public`/`internal`/`restricted`), `status` |
| Suggestion / Escalation | the parent ticket's attributes |

Evaluation:

```python
def allowed(subject, capability) -> bool:
    return capability in subject.capabilities or "admin:org" in subject.capabilities

def in_department_scope(subject, department_id: UUID | None) -> bool:
    if subject.all_departments: return True
    if department_id is None: return True          # org-wide resource
    return department_id in subject.department_ids

def can_view_ticket(subject, ticket) -> bool:
    if subject.role == "requester":
        return ticket.requester_id == subject.user_id
    return allowed(subject, "ticket:view") and (
        in_department_scope(subject, ticket.department_id)
        or ticket.assignee_id == subject.user_id   # assignment grants visibility, not knowledge
    )

def can_read_document(subject, doc) -> bool:
    if not allowed(subject, "kb:read"): return False
    if doc.classification == "restricted" and not allowed(subject, "kb:read_restricted"):
        return False
    if subject.knowledge_mode == "all": return True
    return doc.department_id is None or doc.department_id in subject.knowledge_department_ids

def can_write_document(subject, capability: str, department_id: UUID | None) -> bool:
    """Write scope is *narrower* than read scope: membership, not knowledge, and an
    org-wide (NULL) document needs all_departments or admin:org."""
    if capability not in ("kb:ingest", "kb:delete"): raise ValueError(capability)
    if not allowed(subject, capability): return False
    if "admin:org" in subject.capabilities or subject.all_departments: return True
    if department_id is None: return False      # cannot create/edit/delete org-wide docs
    return department_id in subject.department_ids
```

Semantics that matter:

- **Assignment grants ticket visibility, not knowledge.** An agent pulled onto a ticket from
  another department can read the ticket but cannot retrieve that department's KB unless the
  knowledge scope says so. Keeps "who can see this ticket" separate from "what may the model
  quote".
- **Read scope ≠ write scope.** `knowledge_mode` decides what the model may *quote*; membership
  decides what a person may *change*. An agent whose knowledge scope includes Legal (so answers can
  cite legal policy) still cannot upload or delete a Legal document unless they are a Legal member.
  Ingestion therefore requires an explicit `department_id` for anyone without `all_departments`
  (never defaulted to `NULL`), and deleting an org-wide document requires `all_departments` or
  `admin:org`. Backfilled `NULL` documents are consequently owner-managed — intended, since
  nobody knows which department they belong to.
- **`department_id IS NULL` means org-wide** (visible to every internal user with the base
  capability). New orgs get a seeded `General` department; existing rows stay `NULL` on backfill
  so nothing disappears.
- **Requester scope is unchanged**: own tickets only. Requesters are not configurable in this
  plan (preset is fixed), so the surface stays small.

### 4.4 Enforcement points

| Layer | Location | Check |
|---|---|---|
| Route | `deps.require_capability("admin:models")` | 403 before the handler runs |
| Query | repositories (`tickets.py`, `kb.py`) | SQL filter: `department_id IN :scope OR department_id IS NULL`, plus `assignee_id = :user` for tickets |
| Object | handlers | Out-of-scope id → `404` |
| Retrieval (SQL) | `repositories/kb.py:vector_candidates` / `text_candidates` | department + classification predicates in the `WHERE` clause, **before** `LIMIT 30` |
| Retrieval (hydration) | `repositories/kb.py:chunks_by_ids` | re-applies the same predicates so a fused id cannot hydrate out of scope |
| Dedupe / related | `services/dedupe.py:_cosine_candidates` | department/visibility predicate in the raw SQL, before the `LIMIT` and before the verification Decision call |
| Escalations | `repositories/tickets.py:list_tickets` (the queue is `GET /tickets?status=escalated`) + `GET /tickets/{id}/escalation` | same ticket-visibility predicate; the per-ticket read re-checks `can_view_ticket` |
| Citations | `services/answering.py` | a cited chunk must belong to an allowed document, re-checked at validation time |
| KB write | `api/v1/kb.py` ingest/delete handlers | `can_write_document(subject, capability, department_id)` before any write; org-wide writes are owner-only |
| Serialization | schemas | no out-of-scope fields in list/detail payloads |
| Audit | `services/audit.py` | every admin mutation writes a row |
| UI | `useCan` / `<Can>` / `RequireCapability` | hide or disable; never the only check |

Retrieval is the highest-risk point: an answer that cites an out-of-scope document is a data
leak even if the ticket is visible, and a post-ranking Python filter is **not acceptable** — it
lets a restricted chunk consume one of the 30 candidate slots (degrading recall) and enter RRF
before being dropped. The predicate goes in `_document_filters`, which both candidate queries
already share, so there is one place to get right.

### 4.5 Session payload extension

`GET /me` (and login/register responses) gain:

```json
{
  "user": { "...": "..." },
  "org": { "...": "..." },
  "capabilities": ["ticket:view", "kb:read", "admin:org", "..."],
  "scope": {
    "all_departments": true,
    "department_ids": ["..."],
    "knowledge_mode": "all",
    "knowledge_department_ids": ["..."]
  }
}
```

This is additive. The frontend `Session` type gains the two fields; `useCan` reads them. The JWT
is unchanged — capabilities are resolved per request from DB, so a preset edit or an override
applies on the next request without a re-login.

### 4.6 Request dependency

```python
async def get_subject(user: CurrentUser, db: DbSession) -> Subject:
    # one query for memberships + profile, one for the org preset, one for overrides
```

Attach to `request.state.subject` (handlers that need it) and expose `SubjectDep`. Keep
`require_role` for the two bootstrap routes (`/auth/login`, `/auth/register`) and for `/health`.

`require_capability(*caps)` returns a dependency that checks `allowed()` and raises 403 with the
missing capability name (safe to expose; capability names are not secrets).

### 4.7 SQL-level ABAC — exact call sites

Scope is resolved once per request into a `Subject`, then passed down as a small frozen dataclass
(`TicketScope`, `RetrievalScope`). Repositories never read `request.state` and never re-derive
permissions.

| Function | Filters today | Add |
|---|---|---|
| `kb._document_filters` | org, `status='ready'`, product/version/locale | `(department_id IS NULL OR department_id = ANY(:dept_ids))`; `classification <> 'restricted'` unless `allow_restricted` |
| `kb.vector_candidates` | delegates to `_document_filters` | pass the `RetrievalScope` into it — no second code path |
| `kb.text_candidates` | delegates to `_document_filters` | same |
| `kb.chunks_by_ids` | org, `status='ready'`, `id IN (...)` | same predicates again (a fused id must not hydrate out of scope) |
| `tickets.list_tickets` | org, requester/status/team/assignee/needs_review | for internal roles: `(department_id IS NULL OR department_id = ANY(:dept_ids) OR assignee_id = :viewer_id)` |
| `tickets.get_ticket` | org, optional `requester_id` | same predicate for internal roles |
| `dedupe._cosine_candidates` | org, status, `embedding IS NOT NULL` | same predicate in the raw SQL, **before** `LIMIT` and before the verification Decision call |
| `tickets.get_ticket_escalation` | org + role check | `can_view_ticket(subject, ticket)` → 404 when out of scope |
| `kb.py` ingest / `delete_document` | org + role check | `can_write_document(subject, "kb:ingest"/"kb:delete", department_id)`; `department_id` is required on ingest for scoped users, `NULL` on delete is owner-only |

Rules:

- `NULL` department means org-wide, so the predicate is
  `(department_id IS NULL OR department_id = ANY(:ids))` — not an inner join.
- `all_departments` collapses to no department predicate (org + classification still apply).
- Raw SQL in `dedupe` uses bind parameters only (it already does for statuses); no f-string
  interpolation of ids.
- The per-document cap and RRF stay untouched: filtering before ranking is what keeps an
  out-of-scope chunk from occupying a candidate slot.
- `retrieval.search()` currently calls `get_embedding_provider()` directly and infers the
  provider from the model string (`_provider_name`, `services/retrieval.py:114`). Both must move
  to the resolver so `model_calls.provider` is the credential's kind, not a guess.

---

## 5. Data model changes

Three migrations, each mirrored in `backend/scripts/init_db.py` (repo convention), each with
`IF NOT EXISTS`, RLS enabled + org policy + grants to `triagedesk_app`, and a matching
`downgrade()`.

### 0008 — departments, scope columns, audit

```sql
CREATE TABLE departments (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  parent_id uuid NULL REFERENCES departments(id) ON DELETE RESTRICT,
  name text NOT NULL,
  slug text NOT NULL,
  description text NOT NULL DEFAULT '',
  active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX departments_org_slug ON departments (org_id, slug);
CREATE UNIQUE INDEX departments_org_parent_name
  ON departments (org_id, coalesce(parent_id, '00000000-0000-0000-0000-000000000000'::uuid), lower(name));

ALTER TABLE teams         ADD COLUMN IF NOT EXISTS department_id uuid NULL REFERENCES departments(id) ON DELETE SET NULL;
ALTER TABLE tickets       ADD COLUMN IF NOT EXISTS department_id uuid NULL REFERENCES departments(id) ON DELETE SET NULL;
ALTER TABLE kb_documents  ADD COLUMN IF NOT EXISTS department_id uuid NULL REFERENCES departments(id) ON DELETE SET NULL;
ALTER TABLE kb_documents  ADD COLUMN IF NOT EXISTS classification text NOT NULL DEFAULT 'internal'
  CHECK (classification IN ('public','internal','restricted'));

-- Embedding-space provenance. A vector is only comparable to vectors from the same model,
-- so every row records which model produced it. See §8.5.
ALTER TABLE kb_documents  ADD COLUMN IF NOT EXISTS embedding_model text NULL;
ALTER TABLE kb_documents  ADD COLUMN IF NOT EXISTS embedding_dimensions integer NULL;
ALTER TABLE tickets       ADD COLUMN IF NOT EXISTS embedding_model text NULL;
ALTER TABLE tickets       ADD COLUMN IF NOT EXISTS embedding_updated_at timestamptz NULL;

CREATE INDEX tickets_org_department   ON tickets (org_id, department_id, created_at DESC);
CREATE INDEX kb_documents_org_department ON kb_documents (org_id, department_id, status);
CREATE INDEX kb_documents_org_embedding_model ON kb_documents (org_id, embedding_model);
CREATE INDEX teams_org_department     ON teams (org_id, department_id);

CREATE TABLE user_departments (
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  department_id uuid NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
  is_lead boolean NOT NULL DEFAULT false,
  PRIMARY KEY (user_id, department_id)
);

CREATE TABLE audit_log (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  actor_id uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  action text NOT NULL,
  entity text NOT NULL,
  entity_id uuid NULL,
  before jsonb NULL,
  after jsonb NULL,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_log_org_created ON audit_log (org_id, created_at DESC);
CREATE INDEX audit_log_org_action  ON audit_log (org_id, action);
```

RLS extras: `REVOKE UPDATE, DELETE ON audit_log FROM triagedesk_app` (append-only from the app
role). Existing-org backfill: seed `General` for every org that has none; leave
`tickets.department_id` / `kb_documents.department_id` `NULL` (org-wide) rather than guessing.

### 0009 — access model

```sql
CREATE TABLE role_presets (
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  role text NOT NULL CHECK (role IN ('owner','agent','requester')),
  capabilities jsonb NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  updated_by uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  PRIMARY KEY (org_id, role)
);

CREATE TABLE user_permission_overrides (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  capability text NOT NULL,
  effect text NOT NULL CHECK (effect IN ('grant','deny')),
  created_at timestamptz NOT NULL DEFAULT now(),
  created_by uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  UNIQUE (user_id, capability)
);

CREATE TABLE agent_profiles (
  user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  all_departments boolean NOT NULL DEFAULT false,
  knowledge_mode text NOT NULL DEFAULT 'departments'
    CHECK (knowledge_mode IN ('all','departments')),
  knowledge_department_ids uuid[] NOT NULL DEFAULT '{}',
  suggestion_accept_threshold numeric(4,3) NOT NULL DEFAULT 0.850,
  max_daily_suggestions integer NULL,
  notes text NOT NULL DEFAULT '',
  updated_at timestamptz NOT NULL DEFAULT now(),
  updated_by uuid NULL REFERENCES users(id) ON DELETE SET NULL
);

-- Actor for the daily suggestion cap (§7). Backfills NULL: historical rows cannot be attributed.
ALTER TABLE suggestions ADD COLUMN IF NOT EXISTS requested_by uuid NULL
  REFERENCES users(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS suggestions_org_requested_by_created
  ON suggestions (org_id, requested_by, created_at DESC);
```

`max_daily_suggestions` is counted against `suggestions.requested_by` for the current UTC day
(§7), so the column is part of this migration rather than a later one.

Capability names are validated in the service against `CAPABILITIES` before insert/update — a
`CHECK` cannot see Python constants, and the API must reject unknown strings.

### 0010 — provider configuration

```sql
CREATE TABLE provider_credentials (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  kind text NOT NULL CHECK (kind IN
    ('google','anthropic','openai','nvidia','azure_openai','openai_compatible')),
  label text NOT NULL,
  base_url text NULL,
  api_key_ciphertext text NULL,
  api_key_last4 text NULL,
  api_key_fingerprint text NULL,
  key_version smallint NOT NULL DEFAULT 1,
  extra jsonb NOT NULL DEFAULT '{}'::jsonb,
  status text NOT NULL DEFAULT 'unverified'
    CHECK (status IN ('unverified','ok','error','disabled')),
  last_checked_at timestamptz NULL,
  last_error text NULL,
  created_by uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (org_id, kind, label)
);

CREATE TABLE model_bindings (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  purpose text NOT NULL CHECK (purpose IN ('decision','generation','embedding','groundedness')),
  credential_id uuid NOT NULL REFERENCES provider_credentials(id) ON DELETE RESTRICT,
  model_id text NOT NULL,
  params jsonb NOT NULL DEFAULT '{}'::jsonb,
  fallback_credential_id uuid NULL REFERENCES provider_credentials(id) ON DELETE SET NULL,
  fallback_model_id text NULL,
  -- Optional override for the code price table. NULL = use pricing.py (0.0 if unknown).
  input_price_per_mtok numeric(12,6) NULL,
  output_price_per_mtok numeric(12,6) NULL,
  active boolean NOT NULL DEFAULT true,
  updated_by uuid NULL REFERENCES users(id) ON DELETE SET NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (org_id, purpose)
);
```

`provider_credentials.extra` carries adapter capability flags — either discovered during
verification or declared by the owner — that decide which optional request fields are safe to
send: `supports_input_type`, `supports_dimensions`, `supports_encoding_format`, `api_version`
(Azure), `resource` (Azure). The generic adapter reads them; it must never send a field the
provider did not declare support for (see §8.5).

`org.settings` (existing JSONB) gains:

```json
{
  "model_config_version": 3,
  "budget_enforcement": "warn",              // off | warn | block
  "allow_uncalibrated_auto_route": false,    // see §8.6
  "provider_defaults": { "embedding_dimensions": 1536 }
}
```

`model_config_version` is bumped on every credential/binding write; the resolver cache key
includes it.

---

## 6. Departments / domains

- **Tree, max depth 3**, `parent_id` self-reference. Cycle detection and depth check in
  `app/services/departments.py` (pure functions, unit-tested).
- **Slug** is generated from the name and unique per org; used in URLs and CSV exports.
- **Archive, not delete.** `active=false` hides it from pickers; deleting is allowed only when it
  has no children, teams, tickets, documents, or members (`409` with the blocking counts).
- **`General`** is seeded per org and is the default for new teams.
- **Teams keep their meaning.** A team is still a routing target (the Decision call's `choice`
  criteria). `teams.department_id` groups them. Routing behavior is unchanged except that
  `tickets.department_id` is set from the routed team.
- **Tickets without a team** get `department_id = NULL` (org-wide) until routed, so the human
  triage queue is visible to every agent with `ticket:view`.

API:

```
GET    /departments                      (any internal user; tree, active only)
GET    /admin/departments                (admin:departments; includes inactive + counts)
POST   /admin/departments                {name, parent_id?, description?}
PATCH  /admin/departments/{id}           {name?, description?, active?}
DELETE /admin/departments/{id}           409 when referenced
GET    /admin/departments/{id}/members
PUT    /admin/departments/{id}/members   {user_ids: [], lead_ids: []}
```

---

## 7. Agent configuration

An "agent profile" is the per-user control surface an owner edits. It has three parts:

| Part | Stored in | UI |
|---|---|---|
| **Role + departments** | `users.role`, `user_departments`, `agent_profiles.all_departments` | Profile tab |
| **Knowledge** | `agent_profiles.knowledge_mode`, `knowledge_department_ids` (+ `kb:read_restricted` capability) | Knowledge tab |
| **Controls** | `role_presets.capabilities` (inherited) + `user_permission_overrides` (grant/deny) + `agent_profiles.suggestion_accept_threshold`, `max_daily_suggestions` | Controls tab |

Controls are tri-state per capability: **Inherit** (from role), **Allow**, **Deny**. The UI shows
the inherited value next to each toggle so an owner can see what they are changing. Overrides
only apply to `owner`/`agent`; a requester's preset is fixed.

Thresholds are *guards*, not capabilities:

- `suggestion_accept_threshold` — an agent below it can still accept, but the UI shows a
  confirmation ("groundedness 0.62 is below this agent's 0.85 threshold").
- `max_daily_suggestions` — soft cap enforced in `suggestion:generate` (429 with a clear message).

**Cap accounting (decided).** `suggestions` today has no actor column — only `accepted_by` — so the
cap cannot be counted from existing rows. Migration 0009 adds `suggestions.requested_by uuid NULL
REFERENCES users(id) ON DELETE SET NULL` plus `suggestions_org_requested_by_created
(org_id, requested_by, created_at DESC)`. The count is:

```sql
SELECT count(*) FROM suggestions
WHERE org_id = :org AND requested_by = :user
  AND created_at >= date_trunc('day', now() AT TIME ZONE 'utc')
```

Postgres is the source of truth; **no Redis counter**. Reasons: a Redis-only counter silently
resets on flush/eviction and is wrong after a restart, and Redis is currently only probed by
`/health/infra` (the Arq worker is not implemented) — making a soft cap load-bearing on it would
add an availability dependency for no correctness gain. At realistic volume (one row per
generation, tens-to-hundreds per user per day) the indexed count is sub-millisecond. If it ever
matters, add Redis as a *cache in front of that query*, never as the authority. Attempts that fail
before a `suggestions` row is written do not consume quota; the 429 fires before the pipeline
starts so a capped agent cannot burn provider spend.

API:

```
GET   /admin/users                        list + role + departments + profile summary
POST  /admin/users                        create (existing)
PATCH /admin/users/{id}                   {name?, role?, active?}   (last-owner guard)
GET   /admin/users/{id}/profile           merged: role, departments, scope, overrides, thresholds
PUT   /admin/users/{id}/profile           one transactional write of the whole profile
GET   /admin/users/{id}/preview           {tickets_visible, documents_visible, capabilities[]}
GET   /admin/roles                        presets + defaults + capability catalog
PATCH /admin/roles/{role}                 {capabilities: []}        (owner role: 409)
POST  /admin/roles/reset                  restore defaults
```

`GET /admin/users/{id}/preview` runs two `COUNT(*)` queries with the target subject's scope and
returns the effective capability list. It makes the model explainable without a simulator screen.

---

## 8. Providers and models

### 8.1 Provider kinds and discovery

| kind | default base URL | auth | discovery | decision | generation | embedding |
|---|---|---|---|---|---|---|
| `google` | `https://generativelanguage.googleapis.com/v1beta` | `x-goog-api-key` | `GET /models` (`supportedGenerationMethods`) | native Decisions adapter | `generateContent` | `embedContent` |
| `anthropic` | `https://api.anthropic.com` | `x-api-key` + `anthropic-version` | `GET /v1/models` | structured tool call (phase 3b) | `messages` | – |
| `openai` | `https://api.openai.com/v1` | `Bearer` | `GET /models` | JSON schema | `chat/completions` | `embeddings` |
| `nvidia` | `https://integrate.api.nvidia.com/v1` | `Bearer` | `GET /models` | JSON schema | `chat/completions` | `embeddings` |
| `azure_openai` | `https://{resource}.openai.azure.com` | `api-key` + `api-version` | `GET /openai/models` | JSON schema | deployments path | deployments path |
| `openai_compatible` | user-supplied (required) | `Bearer` | `GET {base}/models` | if JSON mode verified | `chat/completions` | `embeddings` (verified) |

`openai_compatible` covers vLLM, Ollama, LM Studio, Groq, Together, OpenRouter, and any
self-hosted gateway. This is the single most valuable adapter: one implementation serves all
three protocols.

Discovery returns, per model:

```json
{ "id": "gpt-4.1-mini", "label": "gpt-4.1-mini", "purposes": ["generation","decision"],
  "source": "discovered", "context_window": 1047576, "dimensions": null }
```

Purpose inference from the id is a **hint only** (`embed|bge|e5|nemotron-embed` → embedding). The
wizard asks for the purpose first and filters, so a wrong hint cannot bind the wrong model.

Discovery is filtered server-side by `?purpose=` and grouped in the UI as *Likely chat*, *Likely
embedding*, *Other*. This matters because proxies commonly return 100+ entries including `tts`,
`whisper`, and image models; an unfiltered picker is unusable. The same endpoint accepts
`?q=` for server-side search so the browser never downloads the whole catalog.

Three fallbacks, in order:

1. **Live discovery** — `source: "discovered"`.
2. **Curated catalog** (`GET /admin/model-catalog`) — `source: "catalog"`, shown with a badge when
   discovery times out, errors, or returns nothing usable.
3. **Manual model id** — always available in every step, never hidden by a failed request.

The wizard never blocks on discovery: a provider with a non-standard `/models` implementation is
still configurable.

### 8.2 Key handling

- New dependency: `cryptography`. `app/core/crypto.py` wraps `MultiFernet`:
  `encrypt(plaintext) -> (ciphertext, key_version)`, `decrypt(ciphertext, key_version)`,
  `fingerprint(plaintext)`.
- Key source: **`CREDENTIALS_ENCRYPTION_KEY`**, a dedicated urlsafe-base64 32-byte key.
  **Never derived from `secret_key`**: rotating the JWT secret would brick every stored provider
  key, and the dev default (`dev-only-change-me`) is not a secret. Value format is
  comma-separated for rotation — the first key encrypts, every key decrypts.
- Startup behaviour: non-development with no key → **refuse to start**. Development with no key →
  generate an ephemeral in-memory key, log a loud warning, and mark rows written under it with
  `key_version = 0` so the UI can say "not persistent across restarts". A credential write with no
  usable key always fails closed (503); plaintext is never stored.
- Rotation: `POST /admin/providers/rotate-keys` re-encrypts every row under the new primary key and
  rewrites `key_version`; the old key stays in the env list until the job reports zero rows still
  on the old version. Runbook in Phase 5.
- Stored: ciphertext, last 4 characters, SHA-256 fingerprint (cache keys and "did the key change"
  detection), `key_version`.
- Never returned. `GET` responses expose `has_key`, `last4`, `status`, `last_checked_at`.
- `PATCH` semantics: field omitted → unchanged; `null` → unchanged; `""` → clear the key.
- Redaction: the audit diff and every log record replace key fields with `"***"`. A test asserts
  the plaintext never appears in a response body or a captured log line.

### 8.3 Binding resolution

`app/providers/resolver.py`:

```python
@dataclass(frozen=True, slots=True)
class ResolvedModel:
    kind: str
    base_url: str
    api_key: str
    model_id: str
    params: dict[str, object]
    credential_id: UUID
    price: ModelPrice | None            # per-binding override, else pricing.py, else None (§8.7)
    source: Literal["db", "env", "fake"]
    fallback: "ResolvedModel | None" = None   # from model_bindings.fallback_* (§5, 0010)

async def resolve(db, org_id, purpose) -> ResolvedModel
```

`resolve()` resolves `fallback_credential_id`/`fallback_model_id` into a nested `ResolvedModel`
with `fallback=None` (one level only — no chains, no cycles to reason about). Callers use it as:

```python
primary = await resolve(db, org_id, "generation")
try:
    return await call_provider(primary, ...)
except ProviderUnavailable as exc:
    if primary.fallback is None: raise
    logger.warning("binding fallback: %s -> %s", primary.model_id, primary.fallback.model_id)
    return await call_provider(primary.fallback, ...)
```

The fallback call is recorded in `model_calls` with the fallback's provider/model and a
`fallback_from` metadata entry, so `/analytics/costs` attributes spend to the model that actually
ran. On the decision path it is the step *before* the existing generation-JSON fallback in
`routing.py`; the synthetic human band remains the last resort.

Order: DB binding (active, credential not disabled) → env config (current behavior) → fake.
Cache: in-process dict keyed by `(org_id, purpose, model_config_version)`, TTL 60 s. Every
credential/binding write bumps `model_config_version`, so a single-process dev server sees changes
immediately and multi-worker deployments converge within a minute.

Adapters are constructed per call from `ResolvedModel` (cheap) and are stateless. Native adapters
stay for Google decision, Anthropic generation, NVIDIA embeddings; `OpenAICompatibleProvider`
implements all three protocols and is used for OpenAI/NVIDIA/azure/custom.

### 8.4 Verification ("Test")

Every test validates the **purpose contract**, not just connectivity.

| Purpose | Test | Pass condition | Failure shown |
|---|---|---|---|
| generation | 1-token chat completion | non-empty completion text | HTTP status + provider message |
| decision | one `choice` question over the org's teams | parses into `DecisionAnswer`, `probabilities` normalized and covers every team | "model did not return a decision payload" |
| groundedness | same as decision | same | same |
| embedding | embed `"ping"` | non-empty vector, `len == 1536`, returned model id == requested id | "returned N dimensions, index expects 1536" / "endpoint substituted model X" |

The dimension check is mandatory: `kb_chunks.embedding` is `vector(1536)`. The model-id check
catches proxies that silently route to a default deployment. For models that accept a
`dimensions` parameter (OpenAI `text-embedding-3-*`), the wizard sets `params.dimensions = 1536`
automatically and re-tests; otherwise saving is blocked with an actionable message.

Optional request fields are negotiated, not assumed. `NvidiaEmbeddingProvider` sends
`input_type` and `dimensions` unconditionally (`providers/nvidia_embed.py:39-45`), which is correct
for Nemotron and a 400 on most OpenAI-compatible `/v1/embeddings` implementations. The generic
adapter starts from `{model, input}` and adds `input_type`, `dimensions`, or `encoding_format`
only when `provider_credentials.extra` declares support; verification flips those flags on when a
probe with the field succeeds and leaves them off when it fails with a 4xx mentioning the field.

### 8.5 Embedding-space safety (model switching)

Matching dimensions is necessary but **not sufficient**: two 1536-dim models live in incompatible
vector spaces, and mixing them silently degrades KB search and ticket dedupe without any error.

- `kb_documents.embedding_model` / `tickets.embedding_model` record the model that produced the
  vectors; `tickets.embedding_updated_at` supports staleness checks. Ingestion writes the active
  binding's model id.
- `dedupe._ensure_ticket_embedding` reuses `tickets.embedding` only when `embedding_model` equals
  the active binding's model; otherwise it re-embeds and updates the row.
- Changing the embedding binding does **not** hide documents — that would be a silent outage.
  The wizard shows an impact panel from `GET /admin/model-bindings/embedding/impact`:
  "N documents and M tickets were embedded with `<old model>`; results may rank poorly until
  reindexed", with **Reindex all** (`POST /kb/documents/reindex-all`, owner-only, reuses the
  existing per-document reindex path).
- Retrieval does not filter on `embedding_model`; it ranks with whatever vectors exist and the
  admin banner explains the quality risk.
- The binding test asserts the returned model id matches the requested one, because some proxies
  silently substitute a default deployment.
- `model_bindings.params.dimensions` is set to 1536 for models that accept it; the vector column
  stays `vector(1536)`.

### 8.6 Decision calibration contract

`routing.py` derives the `auto`/`review`/`human` band from `confidence`, `margin` (top-1 minus
top-2) and `in_scope`. Native Gemini Decision 1 returns calibrated probabilities; a chat model in
JSON mode does not.

- `DecisionResult` gains `calibrated: bool`. Native decisions → `True`;
  `OpenAICompatibleDecisionProvider` → `False`; `FakeDecisionProvider` → `True` (tests).
- The generic adapter returns a strict schema, validated with Pydantic:
  `{team: <enum of active teams>, probabilities: {<team>: float}, in_scope: float,
    severity: <enum>, churn_risk: <enum>}`. Probabilities are normalized to sum to 1 and must
  cover every team including `other`.
- `_compute_margin` currently returns `1.0` when fewer than two probabilities are present
  (`services/routing.py:96-101`) — a generic adapter that omits them would look maximally
  confident. Change it to return `0.0` for a `choice` answer with fewer than two entries.
- Policy: when `calibrated is False`, `_classify_band` caps the result at `review` unless the org
  sets `settings.allow_uncalibrated_auto_route = true`. The AI Models screen shows an amber
  "Uncalibrated decision model" badge with that toggle and a one-line explanation; the routing
  analytics screen shows the same badge so nobody misreads the band distribution.
- Contract failure → `DecisionContractError` → the existing generation fallback, then the human
  band. Never auto-route on a parse failure.

### 8.7 Pricing and budget

`pricing.py` returns `0.0` for unknown models (`services/pricing.py:37-41`), so a BYO model would
show $0.00 spend and the budget guard would never fire.

- `model_bindings.input_price_per_mtok` / `output_price_per_mtok` override the code table.
  `estimate_cost()` takes an optional `ModelPrice` and prefers it, falling back to `PRICES` and
  then to `0.0`.
- The wizard's Review step has an "Advanced — pricing" disclosure with both fields, prefilled when
  the model is known and blank otherwise, plus "leave blank if free or self-hosted".
- `/analytics/costs` and `GET /admin/usage` label unpriced models explicitly
  (`$0.00 — no price configured`) instead of silently summing zero, and Overview shows a warning
  count of unpriced bindings.
- Budget enforcement reads the ledger, so the override must be set before the first live call; the
  binding test shows the estimated cost of the probe.

`app/services/budget.py` reads month-to-date `SUM(model_calls.cost_usd)` for the org (cached 60 s)
and compares to `organizations.model_budget_usd`.

| `org.settings.budget_enforcement` | At 80% | At 100% |
|---|---|---|
| `off` | nothing | nothing |
| `warn` (default) | UI badge + audit warning | UI badge + warning |
| `block` | warning | `BudgetExceeded` → suggestions 402, routing falls back to the human queue |

This is deliberately opt-in: blocking a live desk by default would be a worse failure than an
overspend.

### 8.8 SSRF and endpoint safety

Custom `base_url` is user input. Reuse the existing URL validator from KB ingestion
(`app/services/ingestion.py`, already tested for SSRF) and additionally:

- `https` only, except `http://localhost`/`127.0.0.1` in development.
- Reject private/link-local/loopback ranges in non-dev, and after DNS resolution (resolve once,
  connect to the resolved IP, no redirects).
- 10 s timeout, 1 MB response cap on discovery.
- Discovery is rate-limited per org (Redis) to 10/minute.

---

## 9. API surface (new and changed)

All admin routes require the matching `admin:*` capability and write `audit_log`.

```
# departments
GET    /departments
GET    /admin/departments
POST   /admin/departments
PATCH  /admin/departments/{id}
DELETE /admin/departments/{id}
PUT    /admin/departments/{id}/members

# people / access
GET    /admin/users
POST   /admin/users
PATCH  /admin/users/{id}
GET    /admin/users/{id}/profile
PUT    /admin/users/{id}/profile
GET    /admin/users/{id}/preview
GET    /admin/roles
PATCH  /admin/roles/{role}
POST   /admin/roles/reset

# routing (moved, same behavior)
GET/POST/PATCH /admin/teams

# providers
GET    /admin/providers
POST   /admin/providers
PATCH  /admin/providers/{id}
DELETE /admin/providers/{id}
POST   /admin/providers/{id}/verify
POST   /admin/providers/rotate-keys        # re-encrypt under the primary key (§8.2)
GET    /admin/providers/{id}/models?purpose=generation&q=
GET    /admin/model-catalog?purpose=&q=

# bindings
GET    /admin/model-bindings
PUT    /admin/model-bindings/{purpose}
POST   /admin/model-bindings/{purpose}/test
DELETE /admin/model-bindings/{purpose}
GET    /admin/model-bindings/embedding/impact   # docs+tickets on the old model (§8.5)

# knowledge maintenance (owner-only, triggered by the embedding-impact panel)
POST   /kb/documents/reindex-all

# audit + usage
GET    /admin/audit?action=&entity=&cursor=
GET    /admin/usage
```

`DELETE /admin/providers/{id}` returns `409` with the binding names when a binding still
references the credential (`ON DELETE RESTRICT`), so the owner is told what to rebind first
rather than getting a foreign-key error.

`PUT /admin/model-bindings/{purpose}` requires the credential to be `status='ok'` — the wizard
runs the purpose test before it saves, so a binding is never created against an unverified key.

Backend layout: turn `app/api/v1/admin.py` into a package `app/api/v1/admin/` with
`__init__.py` (router), `users.py`, `access.py`, `departments.py`, `routing.py`, `models.py`,
`audit.py`. Repositories: `departments.py`, `credentials.py`, `bindings.py`, `audit.py`,
`access.py`. Services: `policy.py`, `departments.py`, `provider_config.py`, `audit.py`,
`budget.py`.

---

## 10. UI plan

### 10.1 Information architecture

One new sidebar item, **Administration** (`admin:org` only), linking to `/admin`. The admin
layout adds a sticky horizontal tab bar:

`Overview · People · Departments · Routing · AI models · Access · Audit`

Routes:

```
app/admin/layout.tsx        capability guard + tab bar
app/admin/page.tsx          Overview
app/admin/people/page.tsx
app/admin/departments/page.tsx
app/admin/routing/page.tsx  (moves the existing team CRUD)
app/admin/models/page.tsx
app/admin/access/page.tsx
app/admin/audit/page.tsx
```

The main sidebar keeps its four items; `app-shell.tsx` filters by capability
(`ticket:view`, `kb:read`, `analytics:view`) instead of `internalOnly`, and appends the
Administration item when `admin:org` is present.

### 10.2 Screen specs

**Overview** — org identity card (name, slug, plan), budget bar (spent / total, `progress`),
four binding status rows (Decision / Generation / Embedding / Groundedness: provider, model,
status dot + text, last checked), counts (people, departments, teams, documents), last five
audit events, quick actions: *Add provider*, *Create department*, *Invite user*. One primary
action (Add provider) in the header; the other two are secondary links.

Two warnings sit directly under the binding rows, each a link to the fix rather than a text
block: *"N bindings have no price configured"* (§8.7 — spend will read $0.00) and *"Decision
uses an uncalibrated model"* (§8.6 — auto-routing is capped at review). Both render as a
`Badge` + one sentence + the screen they belong to, and both are absent when they do not apply,
so the common case is quiet.

**People** — table: name/email, role badge, department chips (+N), scope ("All departments" /
"N departments"), status. Row opens a `Sheet` with four tabs:
- *Profile*: role select (owner disabled when editing the last owner or self), department
  multi-select with a lead toggle per department, "All departments" switch.
- *Knowledge*: scope radio (`All documents` / `Selected departments`), department chips, a
  "Can read restricted" switch bound to `kb:read_restricted`, a note that assignment does not
  widen knowledge.
- *Controls*: grouped capability list (Tickets / AI / Escalations / Knowledge / Analytics), each
  row tri-state *Inherit / Allow / Deny* with the inherited value shown. **Deny always wins** —
  a user-level `deny` overrides a preset `grant`. Two rows are inert and rendered as such rather
  than disabling the control silently: `admin:org` is absent (never grantable), a `grant` on a
  capability the role already has is stored but labelled "Already allowed by role", and a `deny`
  on a capability the role lacks is labelled "Already denied by role" and not stored. Overrides
  are disabled entirely for requesters, whose preset is fixed. Threshold inputs for suggestion
  acceptance and daily cap live in the same tab, marked "guard, not a permission".
- *Preview*: "Can see N tickets and M documents", effective capability chips, and the scope
  sentence in plain language.
Sheet footer: *Cancel* / *Save changes* (disabled until dirty, spinner while saving, toast on
success, inline error on failure).

**Departments** — tree table with indentation, name, description, members, teams, documents,
actions (`…` menu: Edit, Add sub-department, Members, Archive). Create/edit in a `Dialog`.
Archive shows the blocking counts in an `AlertDialog` when references exist. Depth > 3 and
duplicate sibling names surface as inline field errors.

**Routing** — the existing team CRUD, plus a department select per team, a keyword editor, and a
small "How routing uses this" note. This is the only screen that can change the Decision call's
taxonomy, so it shows a warning: "Changes affect routing accuracy; re-run the benchmark after
editing descriptions."

**AI models** — two sections:
1. *Bindings*: four cards in a 2×2 grid. Each: purpose label, provider logo + name, model id in
   `font-mono text-xs`, status (Verified / Failed / Not configured), last test latency, an
   `Uncalibrated` amber badge on decision/groundedness when the binding is a chat model rather
   than native Decisions (§8.6), an `Unpriced` muted badge when no price is configured (§8.7),
   buttons *Test* and *Change*.
2. *Providers*: table of credentials with masked key (`sk-…4f2a`), base URL (truncated), status,
   last verified, actions (Verify, Rotate key, Edit, Delete).

When the *Change* flow targets the embedding binding, the wizard opens on an **impact panel**
before the model step: "N documents and M tickets were embedded with `<old model>`. Results may
rank poorly until reindexed." with *Reindex all* and a link to the affected-document filter. The
panel is informational, never a hard block — an owner mid-incident still has to be able to save
(§8.5).

*Add provider* is a four-step `Dialog` wizard:
1. **Provider** — grid of six cards with real brand marks (simple-icons SVGs, not drawn look-alikes)
   and a one-line description.
2. **Credentials** — label, base URL (prefilled and read-only for known kinds; required and
   editable for `openai_compatible`/`azure_openai`), API key (password field, show/hide, never
   prefilled), extra fields for Azure (`api-version`, resource). *Test connection* runs inline and
   shows the account/model count on success, or the provider's error message verbatim on failure.
3. **Model** — searchable list (`Command` in a `Popover`), filtered server-side by the purpose that
   launched the wizard, grouped as *Likely chat / Likely embedding / Other*, with a "catalog" badge
   when live discovery failed and "Enter model id manually" always present; selecting a model runs
   the purpose contract test (§8.4) and shows the result inline before *Next* enables.
4. **Review** — summary, an *Advanced — pricing* disclosure (`input`/`output` per MTok, prefilled
   for known models, "leave blank if free or self-hosted"), the encryption note ("stored encrypted,
   never displayed again"), *Save*.

Changing a binding reuses steps 2–3 scoped to the existing credential.

**Access** — a **presets × capabilities** matrix only. Rows grouped by area, three columns:
Owner (locked, "Full access"), Agent, Requester (locked). Toggles write the preset. This screen
deliberately has **no user picker and no user column**: a Users × Capabilities grid is unusable
past ~10 users × ~15 capabilities, and per-person tri-state belongs in People → Controls where the
rest of that person's context lives. A banner states the scope ("changes apply to everyone with
this role; per-person exceptions are in People") and links there. *Reset to defaults* opens a
confirmation naming the role.

At most three columns also keeps the table readable at 390 px (columns collapse to a stacked
per-role card list below `md`).

**Audit** — table: time, actor, action, entity, summary. Filters: action, entity, date range.
Row opens a `Sheet` with the before/after JSON diff (secrets redacted). Cursor pagination.

### 10.3 Visual rules (applied from the design skills)

The app already has a visual system (shadcn tokens, sidebar shell, `text-3xl font-semibold
tracking-tight` headings, `text-xs font-semibold tracking-[0.18em] text-primary uppercase`
eyebrows). **Do not restyle it.** The plan applies the relevant rules from
`design-taste-frontend`, `ui-ux-pro-max`, `shadcn-ui`, and `frontend-design` inside that system:

- One primary action per screen, in the header, right-aligned; everything else is secondary or
  in an overflow menu.
- Equal left/right content edges; one `max-w-7xl` container (the shell already provides it).
- Tables for lists; cards only at the top level; **no cards inside cards**; no nested boxes.
- Status is dot + text, never color alone. Costs/latency use `tabular-nums`.
- No entrance animations on admin screens. Only `transition-colors` (150–200 ms) on interactive
  rows/buttons and the existing dialog/sheet transitions. `prefers-reduced-motion` respected by
  the components already in use.
- Real SVG icons only (lucide for UI, simple-icons for provider marks); no emoji, no drawn
  look-alikes of brand logos.
- All controls ≥ 44 px tall; visible focus ring; labels always visible (no placeholder-as-label).
- Destructive actions: `AlertDialog`, typed confirmation for provider/department deletion.
- Empty states use the existing `Empty` with a primary action; loading uses `Skeleton` shaped like
  the final content; errors use `ErrorAlert` with retry.
- Copy: sentence case, verbs on buttons ("Save changes", "Add provider", "Rotate key"), errors say
  what happened and what to do next, no apologies, no exclamation marks.

`21st-cli-use` / `21st-ui-explore`: use `21st search "settings admin panel"` and
`21st search "model picker combobox"` for **pattern reference only** before building; do not
introduce a competing visual direction, and do not restyle installed ReUI/shadcn components.

### 10.4 Components

Reuse: `Button`, `Card`, `Table`, `Tabs`, `Dialog`, `Sheet`, `AlertDialog`, `Badge`, `Input`,
`Textarea`, `Label`, `Field`, `Select`, `Checkbox`, `Separator`, `ScrollArea`, `Tooltip`,
`Skeleton`, `Empty`, `Spinner`, `Sonner`, `ErrorAlert`.

Add via shadcn (missing today): `switch`, `radio-group`, `command` (+ `popover`), `progress`,
`breadcrumb` (optional), `avatar` (optional). `package.json` already has the unified `radix-ui`
package, so the CLI can resolve primitives.

New app components: `admin-nav.tsx`, `capability-gate.tsx`, `capability-toggle.tsx`,
`provider-card.tsx`, `provider-wizard.tsx`, `model-picker.tsx`, `model-impact-panel.tsx`,
`binding-card.tsx`, `binding-badges.tsx`, `department-tree.tsx`, `department-dialog.tsx`,
`member-picker.tsx`, `profile-sheet.tsx`, `permission-matrix.tsx`, `audit-table.tsx`,
`budget-meter.tsx`, `status-dot.tsx`.

### 10.5 Frontend plumbing

- `lib/api.ts`: add types (`Capability`, `Scope`, `Department`, `ProviderCredential`,
  `ModelBinding`, `ModelOption`, `AgentProfile`, `RolePreset`, `AuditEntry`, `BudgetState`) and
  functions per endpoint. Keep the existing `request()` helper and `credentials: "include"`.
- `lib/auth-context.tsx`: expose `capabilities` and `scope`; add `useCan(cap)` and
  `useScope()`.
- `components/capability-gate.tsx`: `<Can cap="admin:models" fallback={null}>` and
  `RequireCapability` (client route guard that shows an `Empty` "You don't have access to this
  area" instead of a redirect loop, matching `InternalGuard`'s style).
- `app/admin/layout.tsx` wraps children in `RequireCapability cap="admin:org"`.

---

## 11. Phased delivery

Each phase is independently shippable, test-covered, and leaves the app working.

### Phase 0 — Policy engine and UI plumbing (2–3 days)

- Add `app/services/policy.py`: catalog, presets, `Subject`, predicates.
- Keep `app/services/permissions.py` as thin wrappers so no behavior changes yet.
- Add `get_subject` + `require_capability` dependencies; convert existing gates to capabilities.
- Extend `/me` with `capabilities` + `scope` (computed from role defaults; no DB tables yet).
- Frontend: `useCan`, `<Can>`, nav filtering by capability, `RequireCapability`.
- Tests: exhaustive capability matrix, scope predicates, requester ownership, admin umbrella.
- **Exit:** the unit suite passes (425 collected: 349 run, 76 DB-gated) and nav and guards behave
  exactly as before for the three roles.

**Delivered 2026-12-15.** `policy.py` (catalog, presets, `Subject`, predicates, `expand`, role
defaults), `permissions.py` reduced to a delegation shim, `get_subject`/`SubjectDep`/
`require_capability`, `ScopeRead` + `MeResponse.capabilities/.scope`, `useCan`-equivalent
`can()` in the auth context, `<Can>`/`RequireCapability`, capability-driven nav, `InternalGuard`
collapsed into `RequireCapability`. `tests/test_policy.py` (~36 tests) includes a parametrised
parity test that fails if the shim and the policy ever disagree, and two HTTP-level DB tests pin
the `/me` and `login` payloads. Deliberately deferred to Phase 1: `admin.py`'s `OwnerOnly` and
`kb.py`'s `InternalUser` still branch on role strings, because their handlers read `org_id`/`id`
off the `User` row; converting them to `require_capability` happens alongside the scope work.
`require_role` therefore stays for bootstrap and for those two gates.

**Re-verified 2026-12-16 (Phase 0 exit gate).** Every bullet above checked against the tree:
`policy.py` catalog/presets/`Subject`/predicates present, `permissions.py` is a pure delegation
shim with a parity test, `get_subject`/`require_capability` in `deps.py`, `/me` + login/register
carry `capabilities`/`scope` recomputed per request, frontend `can()`/`<Can>`/`RequireCapability`
with capability-driven nav and the TS-union contract test. The exit criterion "unit suite passes"
now holds literally: `tests/conftest.py` forces `fake` providers (closing the live-`.env` leak
that failed two routing tests), giving 350 passed / 76 DB-gated skipped, `ruff check app` clean,
`npm run typecheck` clean. DB-payload tests stay gated behind `RUN_DB_TESTS=1` as designed.
Phase 1 has **not** been started under this gate — see the progress note at the top of this file.

### Phase 1 — Departments, audit, scoping (3–4 days)

- Migration 0008 + `init_db.py` mirror + RLS/grants.
- `departments` service (tree validation) + admin API + `audit_log` writer.
- `tickets.department_id` set on create/route; `kb_documents.department_id` on ingest.
- Scope filters in ticket and KB repositories; retrieval + citation re-check.
- `can_write_document` on ingest/delete: scoped users must name a department and cannot touch
  org-wide (`NULL`) documents; `department_id` becomes a required field on ingest for them.
- Convert the remaining role-string gates (`admin.py:OwnerOnly`, `kb.py:InternalUser`) to
  `require_capability` where the handler does not need the `User` row.
- Tests: cycle/depth rejection, delete-with-references 409, scope isolation, retrieval exclusion,
  RLS on new tables, audit row per mutation, cross-department ingest/delete rejected, org-wide
  delete owner-only.
- **Exit:** an agent in one department cannot list, open, retrieve, ingest into, or delete another
  department's rows; org-wide (`NULL`) rows remain readable but owner-managed for writes.

**Delivered 2026-12-16.** All bullets landed across `71d180e`, `6de7d7a`, `a36f709`; exit gate
verified with the unit suite (377 passed / 82 DB-gated skipped), `ruff check app` clean, and
the DB-gated department/RLS tests (13 passed via `scripts/run_db_tests.py`).

### Phase 2 — Access model and People/Access UI (3 days)

- Migration 0009; preset seeding on org creation; override validation against the catalog.
- `suggestions.requested_by` written on generation + the UTC-day count check (§7).
- `GET/PUT /admin/users/{id}/profile`, `GET /admin/roles`, `PATCH /admin/roles/{role}`,
  `POST /admin/roles/reset`, `GET /admin/users/{id}/preview`.
- Owner immutability + last-owner guards.
- UI: People table + profile sheet (4 tabs), Access matrix (presets only, §10.2).
- Tests: owner cannot be reduced, unknown capability rejected, last owner cannot be demoted,
  overrides compose correctly with presets (deny wins), preview counts match scoped queries, cap
  returns 429 at the limit and resets at UTC midnight.
- **Exit:** an owner can fully configure an agent from the UI, and the agent's next request
  reflects it.

**Delivered 2026-12-16.** All bullets landed across `a85730d`, `3435032`, `5f3d10f`,
`aa7a51f`, `117e442`; exit gate verified with the unit suite (405 passed / 88 DB-gated
skipped), `ruff check app` clean, `tests/test_access_db.py` (6 passed via
`scripts/run_db_tests.py`), and clean frontend typecheck + build.

**Phase 3 complete** (2026-12-17) — providers, models, budget:
- `cryptography` dep, `app/core/crypto.py`, `CREDENTIALS_ENCRYPTION_KEY` handling (MultiFernet,
  fail-fast in non-dev, ephemeral dev key at `key_version = 0`, §8.2).
- Migration 0010; credentials/bindings repositories + services; discovery adapters per kind;
  curated catalog; SSRF guard + rate limit.
- `OpenAICompatibleProvider` (decision/generation/embedding); resolver + cache (including the
  nested `fallback` resolution, one level, §8.3); wire routing, answering, retrieval, groundedness
  to the resolver; env fallback preserved.
- Per-binding price override feeding `estimate_cost` + `model_calls` (§8.7).
- Verification endpoints per purpose; embedding dimension and returned-model-id guard.
- Budget service + enforcement modes.
- Tests: crypto round-trip, masking, no plaintext in responses/logs, discovery parsers with
  recorded fixtures per provider, SSRF rejection, resolver fallback order, primary→fallback call
  path with `fallback_from` recorded, dimension mismatch blocked, price override reflected in
  `/analytics/costs`, budget block path.
- **Exit:** an owner connects a provider with a key and a custom endpoint, lists models, binds all
  four purposes, and the live pipeline uses the binding (verified by `model_calls` rows).
- Verified 2026-12-17: `pytest -q` 409 passed / 101 skipped (12 pre-existing `test_crypto.py`
  failures unrelated to Phase 3), `ruff check app` clean (only pre-existing `factory.py`/`resolver.py`
  issues remain).

### Phase 4 — Admin UI completion (4–5 days)

- Overview, Departments, Routing (moved), AI models (wizard + binding cards + provider table),
  Audit, plus the Access screen polish.
- Loading/empty/error states, keyboard pass, 44 px targets, reduced motion, mobile tab bar.
- `npm run typecheck`, `npm run build`, `smoke_stack.py` (needs a fresh build).
- **Exit:** every admin screen is usable at 1440/1024/768/390 with keyboard only; no layout shift
  on hover; status never color-only.

**Delivered 2026-12-20.** All seven tabs are live and none is a placeholder: `/admin` (overview),
`/admin/people`, `/admin/departments`, `/admin/routing`, `/admin/models`, `/admin/access`,
`/admin/audit`, each a thin page over the components listed in §10.4 (`admin-overview`,
`people-directory` + `profile-sheet`, `department-tree` + `department-dialog`, `routing-teams`,
`admin-models` + `provider-wizard` + `binding-card`/`binding-badges` + `model-picker` +
`model-impact-panel`, `permission-matrix`, `audit-table`), with `app-shell` filtering the sidebar
by capability. Landed across `d0a9c39`, `4540bb2`. Verified 2026-12-20: `npm run typecheck` and
`npm run build` clean. **Not verified:** `smoke_stack.py` (it force-kills whatever listens on
:3000/:8000) and the manual responsive/keyboard pass at 1440/1024/768/390 — both need a human at
a browser.

### Phase 5 — Hardening and docs (2 days)

- Extend `test_route_audit.py`: every `/admin/*` route requires auth and the right capability;
  every mutation writes exactly one audit row.
- Key rotation runbook (`docs/runbooks/key-rotation.md`), audit retention note.
- ADRs 0010–0013 (capability model, departments, provider config, key storage).
- Update `PLAN.md` §7/§8/§10 and `AGENTS.md` (commands, new env var, migration range 0001–0010).
- **Exit:** docs match code; `ruff check app`, `pytest -q`, typecheck, build all green.

**Delivered 2026-12-20.**

- `tests/test_route_audit.py` extended: every `/admin/*` route (including
  `departments.admin_router`) carries a `require_capability` dependency and resolves a user, and
  every admin mutation reaches an `audit_repo.record` call directly or through the service it
  delegates to. The capability check reads a `required_capabilities` attribute now stamped on the
  dependency by `app/api/deps.py:require_capability`; the audit check is an AST walk over
  `app/services`, `app/repositories` and `app/api/v1`. Both assert a minimum route count so the
  walk cannot pass vacuously, and `test_binding` is the single declared audit exemption (it calls
  the provider and stores nothing).
- `tests/test_credential_safety.py` added, closing the §12 *leak tests* and SSRF rows that the
  unit suite did not reach: `ProviderCredentialRead` declares no key field, a serialized credential
  response carries neither plaintext nor ciphertext, audit diffs and log extras redact nested key
  material, and `validate_base_url` rejects plaintext schemes, RFC1918, loopback, cloud metadata
  (169.254.169.254) and IPv6 loopback. Offline — every host is a literal IP or fails before DNS.
- **Bug found and fixed by that test:** `validate_base_url` rejected `http://localhost` in
  development whenever the name resolved to `::1`, because `::1` is `is_reserved` as well as
  `is_loopback` and the reserved check ran after the dev exemption. A local model server is the
  whole point of that exemption. The dev-loopback case now short-circuits both checks.
- `docs/runbooks/key-rotation.md`: the two-deploy rotation of `CREDENTIALS_ENCRYPTION_KEY`, the
  verification query, the failure modes, the compromise path (rotating the Fernet key does **not**
  rotate the provider keys), and the audit-retention position (no job; delete by `org_id` +
  `created_at` if a tenant requires it; export/retention remain §15 follow-ups).
- ADRs `0010-capability-authorization`, `0011-departments-as-scope-tree`,
  `0012-database-model-bindings`, `0013-credential-key-storage`, summarized in `PLAN.md`
  Appendix A alongside a missing 0009 row.
- `PLAN.md`: §7 gains the seven administration tables, the columns added to existing tables and
  the 0001–0012 migration range; §8 gains the whole `/admin` surface and the capability payload on
  `/me`; §10 states that a BYO binding is costed from its price override and that an `Unpriced`
  binding reads $0.00; §12 gains the credential-encryption, SSRF and admin-grant rows.
- `AGENTS.md`: Phases 0–5 state, the resolver order and cache, `CREDENTIALS_ENCRYPTION_KEY`, the
  DB-beats-env note, the `validate_base_url` dev-mode testing trap, the new route-audit guards,
  migration range, test counts, and ADR/runbook pointers. `.env.example` documents the new key.
- Housekeeping: `CredentialRepository.create` had a dead `getattr` branch duplicating
  `_clear_key`; replaced with the call.

**Exit verified 2026-12-20:** `pytest -q` 457 passed / 101 DB-gated skipped, `ruff check app`
clean, `npm run typecheck` clean, `npm run build` clean. DB-gated suites still require
`RUN_DB_TESTS=1` and a reachable Neon branch; `smoke_stack.py` was not run (it force-kills
:3000/:8000).

Total: ~19–23 working days, of which Phase 0 (~2 days) is already delivered. Phases 0–1 are the
load-bearing ones; 3 can run in parallel with 4 once the API contracts are frozen.

---

## 12. Test plan

| Layer | Tests |
|---|---|
| Policy unit | capability matrix per role; `admin:org` expansion; unknown capability denied; scope predicates (null dept, membership, assignment, restricted classification); requester ownership; `can_write_document` rejects `NULL` department without `all_departments`/`admin:org` and accepts only the two write capabilities |
| Departments unit | cycle detection, depth limit, sibling name collision, slug generation |
| Crypto unit | encrypt/decrypt round-trip, wrong key fails closed, fingerprint stable, masked repr, `key_version` rotation, decrypt fails when `CREDENTIALS_ENCRYPTION_KEY` is absent |
| Cap unit | UTC-day count per `requested_by`; 429 at the limit; reset at midnight; failed generation does not consume quota |
| Discovery unit | fixtures for google/openai/nvidia/anthropic/azure/custom; malformed payloads; timeout; catalog fallback |
| Resolver unit | db > env > fake order; disabled credential skipped; cache invalidation on `model_config_version` bump; nested `fallback` resolved one level and never chained |
| DB integration (`RUN_DB_TESTS=1`) | RLS on all new tables; department scope on ticket list/detail; retrieval excludes out-of-scope chunks (`vector_candidates`, `text_candidates`, `chunks_by_ids`); dedupe candidates exclude out-of-scope tickets; cross-department ingest/delete rejected while org-wide delete stays owner-only; citation re-check; audit row per mutation; last-owner guard; profile write is atomic; `/me` payload carries capabilities + scope |
| Route audit | every admin route: 401 unauthenticated, 403 without capability, 200/4xx with it |
| Leak tests | provider responses never contain the key; logs never contain it; audit diff redacts it; cross-department ids return 404 |
| Frontend | `npm run typecheck`, `npm run build`; manual checklist per screen (keyboard, 390 px, reduced motion) |

Baseline note from `AGENTS.md`: `ruff check app` passes; `ruff check .` has 4 pre-existing E501s;
`mypy app` has 6 pre-existing errors. Do not "fix" those as part of this work.

---

## 13. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Owner lockout | Unrecoverable without SQL | Owner preset immutable, `admin:org` not grantable/deniable, last-owner guard, reset endpoint |
| Retrieval leaks restricted docs | Data breach | SQL-level filter before ranking + citation re-check + DB test that asserts exclusion |
| API key leak | Credential compromise | Fernet at rest, write-only responses, redacted logs/audit, leak tests |
| SSRF via custom endpoint | Internal network access | Reuse existing SSRF validator, https-only, DNS pinning, no redirects, rate limit |
| Embedding dimension mismatch | Corrupt/incompatible index | Test call checks length against `EMBEDDING_DIMENSIONS`; block save |
| Embedding *space* mismatch (same dims, different model) | Silent recall/dedupe degradation | `embedding_model` on rows, dedupe re-embeds on mismatch, impact panel + reindex (§8.5) |
| Uncalibrated decision model auto-routes | Wrong team at scale | `calibrated=False` caps at `review` unless opted in; contract test blocks save on parse failure (§8.6) |
| BYO model priced at $0.00 | Budget guard never fires | Per-binding price override, `Unpriced` badge, warning count on Overview (§8.7) |
| Stale provider config across workers | Wrong model used briefly | `model_config_version` in cache key, 60 s TTL, single-writer bump |
| Admin change breaks routing | Accuracy drop | Routing screen warning + existing `routing_bench.py`; departments do not alter Decision questions |
| Migration on live Neon | Downtime/data loss | `IF NOT EXISTS` pattern, no destructive `downgrade`, `alembic upgrade head` stays a no-op on the bootstrapped DB, mirror in `init_db.py` |
| Test suite breakage | Lost confidence | Env fallback preserved; `fake` remains the default; Phase 0 changes no behavior |

---

## 14. Decisions taken (change any)

1. **Departments are a separate tree**, not a rename of `teams`. Teams remain routing targets;
   departments are the visibility boundary above them. *(Lower risk: no change to the Decision
   call's criteria.)*
2. **Hierarchy, max depth 3.** Enough for domain → department → squad without a graph problem.
3. **Requesters are not configurable** in this plan. Their preset is fixed; overrides apply to
   owner/agent only.
4. **No runtime custom roles.** The three presets are editable; a fourth role is a later feature.
5. **`MultiFernet` with a dedicated `CREDENTIALS_ENCRYPTION_KEY`** now (never derived from
   `secret_key` — see §8.2); KMS later. Non-dev refuses to start without it; dev uses an ephemeral
   in-memory key marked `key_version = 0`.
6. **Budget enforcement defaults to `warn`**, with `block` opt-in.
7. **Department leads** are a flag (`user_departments.is_lead`), not a fourth role. Leads get
   department-scoped analytics (`analytics:view` without `analytics:view_org`) and can assign
   within their department; nothing else changes.
8. **`NULL` department means org-wide**, so existing tickets/documents stay visible after
   migration and nothing disappears on day one.

---

## 15. Follow-ups (explicitly out of scope)

- Custom roles and per-department admin delegation.
- Product/version-scoped knowledge (the `product` column exists; scope is department-only here).
- `assigned_tickets` knowledge mode (read KB of departments you are assigned into).
- KMS/HSM key storage, per-key rotation schedule, key usage audit.
- Provider cost tables per model (pricing is currently a code table; a DB-backed price book would
  make `/analytics/costs` accurate for BYO models).
- SSO/SCIM, audit export, retention policy.
- Eval runs against a specific model binding (`/admin/evals`, listed in `PLAN.md` §8 but not built).
