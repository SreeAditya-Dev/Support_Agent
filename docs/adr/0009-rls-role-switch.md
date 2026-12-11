# ADR 0009: Enforce RLS by switching to a non-bypass role per transaction

## Status

Accepted (implementation in migrations 0006 and 0007; applied to Neon after review)

## Context

ADR 0005 chose Postgres row-level security for tenant isolation, and migration
0005 enabled and forced policies on the org-scoped tables. In practice the policies
did nothing:

- The app connects as the Neon owner role (`neondb_owner`), which has `BYPASSRLS`,
  so every policy is skipped for every request.
- `set_org_id` existed but was never called from a request path.
- After a transaction ends, `current_setting('app.org_id', true)` returns `''`,
  not NULL, so an unscoped non-owner query would raise a uuid cast error instead
  of returning zero rows.

Options considered:

1. **Dedicated login role with its own password.** Clean separation, but needs a
   new secret in `.env` and a second connection string.
2. **Switch role per transaction** (`SET LOCAL ROLE triagedesk_app`), keeping the
   owner login. No new credentials; the role is `NOLOGIN NOBYPASSRLS`.
3. **Remove `BYPASSRLS` from the owner.** Not possible on Neon, where the owner is
   a managed superuser.

## Decision

Option 2. Each authenticated request runs `scope_to_org` after the user row is
loaded (`app/api/deps.py:get_current_user`):

- `SET LOCAL ROLE triagedesk_app`, then `SET LOCAL app.org_id`.
- Both are transaction-local, so they cannot leak through the transaction-mode
  pooler (Neon PgBouncer), which is the same reason `set_org_id` uses `SET LOCAL`.
- `triagedesk_app` gets DML on the schema and a `NULLIF(..., '')` policy, so an
  unscoped request sees zero rows.
- Places that drop the transaction-local scope (`rollback()` in the answering
  escalation wrapper) re-apply `scope_to_org` before continuing.

Migration 0007 extends the same rule to `ticket_messages` and `routing_decisions`,
which have no `org_id` column. Their policy checks the parent ticket, which is
itself under RLS.

## Exceptions and consequences

- `users` and `organizations` have no policy. Login scans users across tenants to
  find a matching email, and registration creates the org and its first user before
  any org context exists. Identity rows remain filtered in the repository layer.
- Routes that touch the DB without `CurrentUser` run as the owner login and bypass
  RLS. There are two (`login`, `register`). `tests/test_route_audit.py` fails for
  any other DB route that is not authenticated, so a new one cannot fail open
  silently.
- Scripts and migrations run as the owner and are unaffected.
- Deployment order matters: `triagedesk_app` must exist (migration 0006) before a
  build that calls `scope_to_org` runs, or every authenticated request fails.
- No audit log yet for owner-role access (PLAN §12).

## Verification

- `tests/test_rls.py`: app-role cross-tenant reads and writes are blocked; unscoped
  access returns zero rows; `ticket_messages` and `routing_decisions` follow their
  ticket's org.
- `tests/test_route_audit.py`: every DB route either requires a user or is one of
  the two allowlisted bootstrap endpoints.
