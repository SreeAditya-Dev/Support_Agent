# TriageDesk — API (backend)

FastAPI + Pydantic v2 + SQLAlchemy 2.0 (async) on Postgres. Modular monolith; the
worker will live in `app/workers/` later.

## Run

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

.\.venv\Scripts\python.exe -m alembic upgrade head     # schema (idempotent on the Neon DB)
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

- API docs: <http://localhost:8000/docs>
- Health: <http://localhost:8000/api/v1/health> (never touches infra)
- Infra: <http://localhost:8000/api/v1/health/infra> (503 when Postgres/Redis is down)
- Provider mode: <http://localhost:8000/api/v1/providers>

## API surface (Week 1)

Everything except `/health`, `/health/infra`, `/providers`, `/auth/*` requires a
session (httpOnly cookie, or `Authorization: Bearer <jwt>` for scripts).

| Method | Path | Who | Purpose |
|---|---|---|---|
| POST | `/api/v1/auth/register` | public (bootstrap) | Create org + first owner, log in |
| POST | `/api/v1/auth/login` | public | Email/password → cookie |
| POST | `/api/v1/auth/logout` | public | Clear cookie |
| GET | `/api/v1/me` | any | Current user + org + role |
| POST | `/api/v1/tickets` | any | Create a ticket (requester → own; agent/owner may set `requester_email`) |
| GET | `/api/v1/tickets` | any | List; filters `status`, `team_id`, `assignee_id`, `limit` |
| GET | `/api/v1/tickets/{id}` | any (scoped) | Ticket + messages + latest routing decision |
| PATCH | `/api/v1/tickets/{id}` | any (scoped) | Update `status`, `priority`, `team_id`, `assignee_id` |
| POST | `/api/v1/tickets/{id}/messages` | any (scoped) | Public reply; `is_internal=true` is agent/owner only |
| POST | `/api/v1/tickets/{id}/route` | agent/owner | Route + persist team and confidence |
| POST | `/api/v1/route/preview` | any | Classify without persisting |
| GET | `/api/v1/teams` | any | Active taxonomy for the caller's org |
| GET | `/api/v1/admin/teams` | owner | Full taxonomy (`include_inactive`) |
| POST | `/api/v1/admin/teams` | owner | Create team |
| PATCH | `/api/v1/admin/teams/{id}` | owner | Rename/describe/deactivate |
| GET | `/api/v1/admin/users` | owner | List users in the org |
| POST | `/api/v1/admin/users` | owner | Provision agent/requester |
| POST | `/api/v1/kb/documents` | any | Placeholder ingest (process-local, per org) |
| POST | `/api/v1/kb/search` | any | Placeholder retrieval (process-local, per org) |

`GET /api/v1/admin/users` and `POST /api/v1/admin/users` are beyond PLAN §8 — added so
an owner can staff a tenant without direct SQL. Both are owner-only and org-scoped.

### RBAC

| Role | Tickets | Messages | Teams | Admin |
|---|---|---|---|---|
| `requester` | own only; may set `status=closed` | public replies only | read active | — |
| `agent` | all in org; triage + route | replies + internal notes | read active | — |
| `owner` | all in org; triage + route | replies + internal notes | read all | teams + users |

Cross-tenant access returns **404**, not 403, so a ticket UUID never confirms that
another org's row exists. `org_id` always comes from the session/database — never from a
request body.

## Auth flow

1. `POST /auth/register` creates the organization, its `owner`, and the default team
   taxonomy (`technical`, `billing`, `account`, `shipping_ops`, `sales`, `other`), then
   sets the cookie and returns `{user, org}`. It is **open signup**: in a hosted
   multi-tenant deployment, gate it (invite-only) before exposing the API publicly.
2. `POST /auth/login` looks the email up across orgs. `users` is unique on
   `(org_id, email)`, so we ask for `org_slug` when an email exists in more than one
   tenant. Unknown email and wrong password return the same 401, and an unknown email
   still runs one Argon2 verification so the response time does not reveal accounts.
3. The session is an HS256 JWT (`sub`, `org`, `role`, `iat`, `exp`) in the `td_session`
   cookie: `httponly`, `samesite=lax`, `secure` whenever `APP_ENV != development`
   (override with `COOKIE_SECURE`). TTL is `ACCESS_TOKEN_TTL_MINUTES` (default 60).
4. Every authenticated request re-reads the user row, so a role change or deletion takes
   effect immediately and `org_id`/`role` come from the database rather than the token.
5. `POST /auth/logout` clears the cookie.

**Not implemented yet (deliberate):** refresh tokens, server-side revocation/denylist
(a stolen JWT stays valid until `exp`), login rate limiting, CSRF tokens, email
verification, SSO. RLS is Week 7; scoping here is application-level.

## Infrastructure

Both are configured through the repo-root `.env`; no code changes needed to point at a
different host.

| Service | What | Notes |
|---|---|---|
| Postgres (Neon) | tickets, KB, routing decisions, cost ledger | Postgres 18.7 + pgvector 0.8.7 + pg_trgm |
| Redis (Cloud) | answer cache (L0), rate limits, Arq queue | Redis 8.8 |

```powershell
# Alembic owns the schema now; this remains for a quick manual bootstrap (idempotent)
.\.venv\Scripts\python.exe scripts\init_db.py

# prove everything works: connect, pgvector round-trip, Redis round-trip
.\.venv\Scripts\python.exe scripts\verify_infra.py
```

### URL handling

`app/core/db.py:normalize_url()` rewrites the connection string on the way in:

| In | Out | Why |
|---|---|---|
| `postgresql://` | `postgresql+asyncpg://` | SQLAlchemy needs the async driver |
| `sslmode=require` | `ssl=require` | asyncpg raises `TypeError` on `sslmode` |
| `channel_binding=require` | *(dropped)* | libpq-only; asyncpg rejects it |

Keep passing Neon's URL verbatim — the normalization is not something you should do by hand.

### Pooled vs direct endpoints

A `-pooler` host (Neon, Supabase, pgbouncer) runs in transaction mode and cannot keep
server-side prepared statements. `build_engine()` detects the pooler host and sets
`statement_cache_size=0` automatically; without it you get intermittent
`DuplicatePreparedStatementError` under load.

DDL needs session mode. `migration_url()` uses `DATABASE_URL_DIRECT` when set, otherwise
`DATABASE_URL` with `-pooler` stripped from the host. Runtime always uses the pooled
`DATABASE_URL`.

### Cold-start latency

Neon suspends idle compute. The **first** connection after an idle period takes ~4–5 s;
warm connections are ~20–40 ms. Redis Cloud's first TLS handshake is ~1.5 s, then
single-digit ms. Don't read these numbers as the steady-state p95 for the eval harness —
measure warm.

## Migrations (Alembic)

```powershell
cd backend
.\.venv\Scripts\python.exe -m alembic current        # revision applied to the DB
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic revision -m "add x"
```

- `alembic/env.py` is async (asyncpg) and resolves the URL itself; there is no
  `sqlalchemy.url` in `alembic.ini`, so no connection string is tracked.
- `0001_initial_schema` mirrors `scripts/init_db.py` exactly and uses `IF NOT EXISTS`
  for every object. It therefore works on **both** a fresh database and the
  already-bootstrapped Neon database (where it is a no-op that Alembic then stamps).
- Its `downgrade()` drops all ten tables. Never run it against data you care about.
- Autogenerate compares against `app/domain/models.py`, which declares only the six
  Week-1 tables (`organizations`, `users`, `teams`, `tickets`, `ticket_messages`,
  `routing_decisions`). Until the KB/suggestion/cost models are added (Week 2), write
  revisions by hand rather than accepting an autogenerated drop.

## Tests

```powershell
cd backend

# unit only — no network, no DB (RBAC, JWT/passwords, URL/slug normalisation)
.\.venv\Scripts\python.exe -m pytest -q

# + Postgres integration tests (auth, RBAC, tickets, messages, teams, routing, KB)
$env:RUN_DB_TESTS = "1"
.\.venv\Scripts\python.exe -m pytest tests/test_api_db.py -q
```

The DB tests run inside one outer transaction that is always rolled back
(`join_transaction_mode="create_savepoint"`), so they never truncate or drop tables and
leave no rows behind. They target `TEST_DATABASE_URL` if set, else `DATABASE_URL`.

Live HTTP smoke test — boots uvicorn on :8123, registers a throwaway org, exercises the
authenticated flow, logs out, shuts down. **It writes to the configured database**
(delete `organizations.slug LIKE 'smoke-test-%'` afterwards):

```powershell
.\.venv\Scripts\python.exe scripts\smoke.py
```

Config check (prints resolved provider models + key presence, never the keys):

```powershell
.\.venv\Scripts\python.exe scripts\verify_settings.py
```

Do **not** run `scripts/smoke_stack.py` from the repo root unless ports 3000/8000 are
free — it force-kills whatever listens there. It also needs a fresh `npm run build`.

## Layout

```
app/
  api/
    deps.py      DB session (commit/rollback per request), current_user, require_role
    v1/          health (+ /health/infra, /providers), auth, me, tickets, teams,
                 admin (users + teams), kb
  core/          config (repo-root .env), logging, db (engine/session/URL handling),
                 security (Argon2 + JWT), redis
  domain/        models (SQLAlchemy 2.0), schemas (Pydantic API boundary)
  repositories/  org-scoped queries: users/orgs, teams, tickets/messages, routing
  providers/     DecisionProvider / EmbeddingProvider / GenerationProvider
                 + fake, gemini_decision, anthropic_gen, nvidia_embed
  services/      permissions (pure RBAC), accounts (register/provision/seed),
                 routing (model ladder L2)
  workers/       (empty — Arq jobs land in Week 2)
alembic/         env.py + versions/
scripts/         init_db.py, verify_infra.py, verify_settings.py, smoke.py
tests/
```

## Provider modes

Set in the repo-root `.env`:

| Variable | `fake` (default) | `live` |
|---|---|---|
| `DECISION_PROVIDER` | keyword router, no network | `gemini-decision-1` Decisions API |
| `EMBEDDING_PROVIDER` | hash vectors, no network | NVIDIA NIM `nemotron-3.5-embed-8b` |
| `GENERATION_PROVIDER` | echo first chunk, no network | `claude-haiku-5-5` grounded JSON answer |

The fake providers let the app boot with **zero credentials**. Flip one switch at
a time and hit `POST /api/v1/route/preview` (authenticated) to confirm the live path.

## Gotchas (from PLAN.md §4.3)

- Nemotron: `input_type="passage"` when indexing, `"query"` when searching.
  Wrong mode fails **silently** with degraded recall.
- Haiku 5.5 tokenizes ~30% heavier than Haiku 4.5 — budget accordingly.
- Decision 1 returns **zero output tokens**; never use it to compose prose.
- Never accept `org_id` from a request body — derive it from the session.

## Gotchas (infrastructure, learned the hard way)

- **asyncpg rejects `sslmode` and `channel_binding`.** Both are libpq conventions that Neon's
  connection-string generator emits. Always go through `normalize_url()`; never hand a Neon
  URL straight to `create_async_engine()`.
- **`prepared_statement_cache_size` is not an asyncpg kwarg.** It is a SQLAlchemy-dialect
  knob. Forwarding it to asyncpg via `connect_args` raises `TypeError: unexpected keyword
  argument`. Use asyncpg's own `statement_cache_size`.
- **`connection.begin()` inside `engine.connect()` raises `InvalidRequestError`** — the
  connection has already autobegun. Use `engine.begin()` instead.
- **`SHOW ssl` reports the server's setting, not yours.** Neon returns `off` even on a
  perfectly working TLS connection. Verify TLS by requiring it (`ssl=require`) and confirming
  the connect succeeds, not by reading `SHOW ssl`.
- **`HTTP_422_UNPROCESSABLE_ENTITY` is deprecated** in current Starlette; use
  `HTTP_422_UNPROCESSABLE_CONTENT`.
