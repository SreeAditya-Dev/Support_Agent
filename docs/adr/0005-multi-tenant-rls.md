# ADR 0005: Multi-tenant + RLS from day 1

## Status

Accepted

## Context

TriageDesk is open-source software "any company can self-host," which means it
must be multi-tenant from day 1. Retrofitting tenant isolation later is painful
and error-prone. Options considered:

- **Single-tenant, add later**: simpler early schema, but every query must be
  retrofitted with `org_id` filters and cross-tenant leaks are a recurring
  incident class.
- **Multi-tenant + Postgres RLS from day 1**: every table has `org_id`; RLS is
  enforced with `SET LOCAL app.org_id` inside each transaction; integration
  tests verify cross-tenant access returns 404, never 403.

## Decision

Multi-tenant from day 1 with Postgres RLS. `org_id` is derived from the
session, never accepted from the client body. Cross-tenant IDs return 404.

## Consequences

- **Positive**: Tenant isolation is enforced at the database layer, not just in
  application code; matches the "any company can self-host" requirement;
  cross-tenant leak tests are straightforward.
- **Negative**: Every query must run inside a transaction with `SET LOCAL
  app.org_id`; the pooler (PgBouncer, transaction mode) does not preserve plain
  `SET` session state; RLS is not yet implemented in Week 5 code (planned Week 7)
  but the schema and repositories are `org_id`-scoped.
- **Cross-tenant responses**: returning 404 (not 403) avoids confirming that a
  UUID exists in another tenant.

## Alternatives considered

- Single-tenant with later multi-tenancy (rejected: retrofitting is painful)
