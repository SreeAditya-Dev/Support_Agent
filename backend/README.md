# TriageDesk — API (backend)

FastAPI + Pydantic v2. Modular monolith; the worker will live in `app/workers/` later.

## Run

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

uvicorn app.main:app --reload --port 8000
```

- API docs: <http://localhost:8000/docs>
- Health: <http://localhost:8000/api/v1/health>
- Provider mode: <http://localhost:8000/api/v1/providers>

Requires `httpx` for the test client — included in dev deps.

## Infrastructure

Both are configured through the repo-root `.env`; no code changes needed to point at a
different host.

| Service | What | Notes |
|---|---|---|
| Postgres (Neon) | tickets, KB, routing decisions, cost ledger | Postgres 18.7 + pgvector 0.8.7 + pg_trgm |
| Redis (Cloud) | answer cache (L0), rate limits, Arq queue | Redis 8.8 |

```powershell
# create extensions + the 10 P0 tables + HNSW/GIN indexes (idempotent)
.\.venv\Scripts\python scripts\init_db.py

# prove everything works: connect, pgvector round-trip, Redis round-trip
.\.venv\Scripts\python scripts\verify_infra.py
```

`GET /api/v1/health/infra` exposes the same probe over HTTP and returns **503** if either
dependency is down.

### URL handling

`app/core/db.py:normalize_url()` rewrites the connection string on the way in:

| In | Out | Why |
|---|---|---|
| `postgresql://` | `postgresql+asyncpg://` | SQLAlchemy needs the async driver |
| `sslmode=require` | `ssl=require` | asyncpg raises `TypeError` on `sslmode` |
| `channel_binding=require` | *(dropped)* | libpq-only; asyncpg rejects it |

Keep passing Neon's URL verbatim — the normalization is not something you should do by hand.

### Pooled endpoints

A `-pooler` host (Neon, Supabase, pgbouncer) runs in transaction mode and cannot keep
server-side prepared statements. `build_engine()` detects the pooler host and sets
`statement_cache_size=0` automatically. Connecting through the pooler without this produces
intermittent `DuplicatePreparedStatementError` under load — not on the first request, which
is what makes it nasty to debug.

### Cold-start latency

Neon suspends idle compute. The **first** connection after an idle period takes ~4–5 s; warm
connections are ~20–40 ms. Redis Cloud's first TLS handshake is ~1.5 s, then single-digit ms.
Don't read these numbers as the steady-state p95 for the eval harness — measure warm.

## Tests

```powershell
pytest -q
```

Live HTTP smoke test (boots uvicorn on :8123, exercises every endpoint, shuts down):

```powershell
.\.venv\Scripts\python scripts\smoke.py
```

Config check (prints resolved provider models + key presence, never the keys):

```powershell
.\.venv\Scripts\python scripts\verify_settings.py
```

## Layout

```
app/
  api/v1/        health (+ /health/infra), tickets, kb routers
  core/          config (repo-root .env), logging, db (engine/session),
                 redis (client + cache helpers)
  domain/        pydantic schemas
  providers/     DecisionProvider / EmbeddingProvider / GenerationProvider
                 + fake, gemini_decision, anthropic_gen, nvidia_embed
  services/      routing (model ladder L2)
  workers/       (empty — Arq jobs land in Week 2)
scripts/
  init_db.py        extensions + P0 tables + HNSW/GIN indexes
  verify_infra.py   live postgres/pgvector/redis proof
  verify_settings.py resolved config, keys redacted to lengths
  smoke.py          8-endpoint HTTP smoke on :8123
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
a time and hit `/api/v1/route/preview` to confirm the live path works.

## Gotchas (from PLAN.md §4.3)

- Nemotron: `input_type="passage"` when indexing, `"query"` when searching.
  Wrong mode fails **silently** with degraded recall.
- Haiku 5.5 tokenizes ~30% heavier than Haiku 4.5 — budget accordingly.
- Decision 1 returns **zero output tokens**; never use it to compose prose.
- Never accept `org_id` from a request body — derive it from the session (Week 1).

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

## Alembic

Not scaffolded yet — `scripts/init_db.py` bootstraps the schema so the database is usable
now. Alembic migrations take over in Week 1; the bootstrap uses `IF NOT EXISTS` throughout so
it can coexist with an initial Alembic revision that stamps the same tables.
