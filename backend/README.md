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

## API surface (Week 2)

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
| POST | `/api/v1/kb/documents` | owner/agent | Ingest JSON paste (`title`, `content`, filters) |
| POST | `/api/v1/kb/documents/upload` | owner/agent | Ingest multipart file (PDF/MD/TXT/HTML, 20 MB) |
| POST | `/api/v1/kb/sources` | owner/agent | Ingest one public URL (single page, `http(s)` only) |
| GET | `/api/v1/kb/documents` | owner/agent | List documents + status + chunk count |
| POST | `/api/v1/kb/documents/{id}/reindex` | owner/agent | Re-embed the document's stored chunks |
| POST | `/api/v1/kb/search` | owner/agent | Hybrid retrieval (vector + FTS → RRF) |

`GET /api/v1/admin/users` and `POST /api/v1/admin/users` are beyond PLAN §8 — added so
an owner can staff a tenant without direct SQL. Both are owner-only and org-scoped.

## Knowledge base (Week 2)

Ingestion and retrieval are on Postgres now. The Week-1 placeholder store (a module-level
dict that lost everything on restart) is gone.

### Ingestion pipeline

`app/services/ingestion.py`: parse → clean → chunk → embed → persist.

| Step | Behaviour |
|---|---|
| Sources | JSON paste, multipart upload, single public URL |
| Formats | PDF (`pymupdf`), Markdown, plain text, HTML (stdlib `HTMLParser` — nav/script/style/footer dropped, headings become `#`, `<pre>` becomes a fenced block) |
| Limits | **20 MB** upload, **5 MB** fetched page, **10 s** fetch timeout, MIME allowlist (`application/pdf`, `text/markdown`, `text/plain`, `text/html`, `application/xhtml+xml`) with a `.pdf/.md/.txt/.html` extension fallback |
| SSRF guard | `http(s)` only, no credentials in the URL, hostnames resolving to loopback/private/link-local/reserved/multicast are refused, every redirect hop is re-validated |
| Cleaning | Line endings + invisible characters normalised; runs of spaces collapsed **outside** fenced code only |
| Chunking | Heading-aware (`ATX`), ~**700 tokens** (~4 chars/token) per chunk, **12%** overlap, bullets/code kept verbatim, `section_path` like `Refunds > Partial refunds` |
| Embedding | `EmbeddingProvider.embed(..., input_type="passage")`, batched 32 at a time, dimension-checked against `EMBEDDING_DIMENSIONS` before the insert |
| Persistence | `kb_documents` (`pending` → `ready`/`failed`) + `kb_chunks` (`embedding`, `token_count`, `section_path`) |
| Idempotency | `kb_documents.content_hash` = SHA-256 of the normalised text; re-posting the same text to the same org returns the existing document with `reused: true` and writes nothing |
| Searchability | Only `status='ready'` documents are ever returned — a half-ingested document is invisible |

`tsv` is a **generated** column (`to_tsvector('simple', content)`), so `KbChunk.tsv` is
mapped read-only via `Computed`; Postgres fills it and SQLAlchemy never inserts it.

### Hybrid retrieval

`app/services/retrieval.py` + `app/repositories/kb.py`:

1. **Candidates** — pgvector cosine top **30** (`HNSW`, `vector_cosine_ops`) and Postgres
   full-text top **30** (GIN on `tsv`, `ts_rank_cd`). The tsquery is built in Python from
   lowercased alphanumerics **OR-ed** together, so user punctuation can never produce a
   syntax error and a long conversational query still matches.
2. **Filters before ranking** — `org_id`, `status='ready'`, `product`, `version`, `locale`
   are all in the SQL `WHERE` of *both* candidate queries. Nothing is post-filtered, so a
   foreign or non-ready chunk cannot reach the fusion step.
3. **Fusion** — Reciprocal Rank Fusion, `k=60`:
   `score = Σ 1 / (k + rank_i)`. No score normalisation needed, which is exactly why it
   survives mixing a cosine similarity with a `ts_rank_cd` value.
4. **Diversity** — at most **3** chunks per document (configurable per request).

Deferred (documented, not forgotten): the multilingual cross-encoder reranker over the
top 20 → top 6, LLM query rewrite, MMR, and `suggestions`/answer generation — Weeks 3–4.

### Week-2 deviations from PLAN §6.1

- **No object storage.** The original bytes are dropped after parsing; `reindex` re-embeds
  the stored chunk text instead of re-parsing the file. MinIO/S3 `storage_key` arrives
  with attachments.
- **PDF page numbers are not preserved** (no metadata column, no Week-2 migration). A PDF
  chunk's `section_path` is the document title.
- **Single-page URL fetch only** — no sitemap crawl, no `robots.txt` handling.
- **DNS rebinding is not mitigated** between the SSRF check and the request. Week 7.

### RBAC

KB endpoints are **owner/agent only**. A requester cannot list, ingest, reindex or search;
they get `403`. Cross-tenant document ids return `404`, never `403`.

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
- **Week 2 added no revision.** `kb_documents` and `kb_chunks` already existed in
  `0001`; adding the ORM models changed Python only. Do not run `alembic revision
  --autogenerate`: it compares against `app/domain/models.py`, which now declares eight
  of the ten tables, and would propose dropping `suggestions` and `model_calls`. Write
  revisions by hand until every table is modelled.

## Tests

```powershell
cd backend

# unit only — no network, no DB (RBAC, JWT/passwords, URL/slug normalisation,
# KB chunking/HTML cleaning/MIME + SSRF guard/RRF)
.\.venv\Scripts\python.exe -m pytest -q

# + Postgres integration tests (auth, RBAC, tickets, messages, teams, routing,
# KB ingest/search/filters/isolation/reindex/upload — no network either)
$env:RUN_DB_TESTS = "1"
.\.venv\Scripts\python.exe -m pytest tests/test_api_db.py tests/test_kb_db.py -q
```

The DB tests run inside one outer transaction that is always rolled back
(`join_transaction_mode="create_savepoint"`), so they never truncate or drop tables and
leave no rows behind. They target `TEST_DATABASE_URL` if set, else `DATABASE_URL`.
The KB suite monkeypatches `ingestion.fetch_url`, so URL ingestion is covered without
touching the network; the SSRF guard is unit-tested directly.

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
                 admin (users + teams), kb (ingest/upload/url/list/reindex/search)
  core/          config (repo-root .env), logging, db (engine/session/URL handling),
                 security (Argon2 + JWT), redis
  domain/        models (SQLAlchemy 2.0), schemas (Pydantic API boundary)
  repositories/  org-scoped queries: users/orgs, teams, tickets/messages, routing, kb
  providers/     DecisionProvider / EmbeddingProvider / GenerationProvider
                 + fake, gemini_decision, anthropic_gen, nvidia_embed
  services/      permissions (pure RBAC), accounts (register/provision/seed),
                 routing (model ladder L2), ingestion (parse/clean/chunk/embed),
                 retrieval (hybrid vector + FTS, RRF)
  workers/       (empty — Arq jobs are not implemented yet)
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
- **`pymupdf` is pinned to `<2`.** The 2.x wheel pulls `pymupdf-layout` → `onnxruntime` +
  `numpy` (~80 MB extra) for a layout model the text extractor does not use.
- **`kb_chunks.tsv` is `GENERATED ALWAYS ... STORED`.** Mapping it with `Computed` is what
  keeps SQLAlchemy from trying to write to it (`GeneratedAlwaysError`); Postgres
  recomputes it from `content`, so never `INSERT`/`UPDATE` that column.
