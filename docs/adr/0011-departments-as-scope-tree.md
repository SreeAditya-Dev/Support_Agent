# ADR 0011: Departments are a separate scope tree, not a rename of teams

## Status

Accepted (implemented in Phase 1 of `docs/plans/rbac-abac-admin-console.md`;
migration 0008; `app/services/departments.py`)

## Context

ABAC (ADR 0010) needs a visibility boundary: "this agent sees Billing, not Security".
`teams` already existed and looked like that boundary — it has names, descriptions and
every ticket points at one.

But `teams` is the **Decision call's taxonomy**: the router is given the team list and
their descriptions, and predicts one (`PLAN.md` §5). Reusing it for visibility would
mean every visibility change (adding a department, splitting one) rewrites the prompt
the classifier sees, and routing accuracy moves for reasons nobody connected to the
change. The `routing_bench.py` golden set would shift under an admin action that had
nothing to do with routing.

Options considered:

1. **Reuse `teams` as the scope boundary.** No new table, but couples visibility
   administration to classifier accuracy.
2. **A flat list of departments.** Simple, but real orgs nest (domain → department →
   squad) and a flat list forces either duplication or coarse scope.
3. **A separate department tree**, with teams grouped under it.

## Decision

Option 3. `departments` is its own table and its own tree:

- Teams stay routing targets and keep their descriptions; `teams.department_id` only
  groups them. **Grouping a team under a department never changes what the router
  predicts.**
- **Max depth 3** (`MAX_DEPTH`), enough for domain → department → squad without a graph
  problem. Cycles, depth overflow and sibling name collisions are rejected as inline
  field errors.
- Shape rules are pure functions in `app/services/departments.py` (no I/O); whether a
  parent exists and whether a row can be deleted are questions about rows and live in
  `app/repositories/departments.py`, which hands the pure functions the parent map it
  just read.
- **Membership is direct, not inherited.** Being a member of *Support* does not grant
  *Support / Escalations*. A tree walk would silently widen every grant made in the
  admin UI; if inheritance is ever wanted it is added in one place.
- **`NULL` department means org-wide.** Existing tickets and documents stay visible
  after the migration and nothing disappears on day one. Org-wide documents are readable
  by everyone in scope but writable only by `admin:org` (`ALL_DEPARTMENTS_WRITERS`).
- Every org is seeded with a `General` root; new teams default into it.
- **Leads are a flag** (`user_departments.is_lead`), not a fourth role: a lead gets
  department-scoped analytics and may assign within their department.

## Exceptions and consequences

- Two hierarchies now exist (departments for visibility, teams for routing) and an admin
  has to understand both. The Routing screen carries the warning that it, and only it,
  changes routing accuracy.
- Scope must be applied in SQL on every list and retrieval path — tickets, KB documents,
  `vector_candidates`, `text_candidates`, `chunks_by_ids`, and dedupe candidates — not
  after ranking, or a restricted chunk influences the result even when it is filtered
  from the citations.
- Scoped users must name a department when ingesting and cannot touch org-wide documents;
  `department_id` is effectively required for them on ingest.
- Deleting a department with references returns 409 with the blocking counts rather than
  cascading.
- Product/version-scoped knowledge is a follow-up; the `product` column exists but scope
  here is department-only.

## Verification

- `tests/test_departments.py`: cycle detection, depth limit, sibling name collision,
  slug generation.
- `tests/test_departments_db.py`, `tests/test_rls.py` (`RUN_DB_TESTS=1`): scope isolation
  on list and detail, retrieval excludes out-of-scope chunks, cross-department ingest and
  delete rejected, org-wide delete stays owner-only, RLS on the new tables, one audit row
  per mutation.
- `scripts/routing_bench.py`: the 51-ticket golden set is unchanged by department edits.
