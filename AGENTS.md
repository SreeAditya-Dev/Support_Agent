# AGENTS.md

## Repo shape

- `backend/` — FastAPI app. Entrypoint `app/main.py`; routers in `app/api/v1/`; provider adapters in `app/providers/`; routing in `app/services/routing.py`.
- `frontend/` — Next.js 15 App Router UI. API client in `lib/api.ts`; intake form in `components/ticket-intake.tsx`.
- `PLAN.md` — design intent (architecture, routing, model ladder, cost). `PLAN.md` §9.2 still says `apps/api`/`apps/web`; the real directories are `backend/`/`frontend/`.
- Current state: routing, ticket, and KB endpoints work with **in-memory stores**. Postgres/pgvector + Redis plumbing and `scripts/init_db.py` exist, but auth, orgs/RLS, Alembic migrations, the Arq worker, Docker Compose, and CI are **not implemented**.
- Git repo on `main`, remote `origin` → `github.com/SreeAditya-Dev/Support_Agent`. No CI
  workflow yet; verification is via the local scripts below, not git/CI.
- Commit history is Conventional Commits, one concern per commit (`chore:`, `docs:`,
  `feat(api):`, `feat(web):`, `feat(infra):`, `test(api):`, `test(e2e):`). 52 files tracked;
  `.env`, `.env.local`, `.venv/`, `node_modules/`, `.next/`, and `.opencode/` are ignored.

## Commands (Windows PowerShell)

Backend — use the existing venv (`.venv` is already installed; if missing, run `python -m venv .venv` then `.\.venv\Scripts\pip install -e ".[dev]"` from `backend`):

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pytest tests/test_routing.py::test_fake_router_routes_billing -q
.\.venv\Scripts\python.exe -m ruff check app
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

Frontend:

```powershell
cd frontend
npm run dev        # :3000
npm run typecheck
npm run build
npm run start      # :3000; smoke_stack uses this, not the dev server
```

Root verification:

```powershell
backend\.venv\Scripts\python.exe scripts\smoke_stack.py          # full stack; needs a fresh npm run build
backend\.venv\Scripts\python.exe backend\scripts\init_db.py      # idempotent schema bootstrap
backend\.venv\Scripts\python.exe backend\scripts\verify_infra.py # Postgres + pgvector + Redis round-trip
```

Run `backend\scripts\smoke.py` from `backend` (`.\.venv\Scripts\python.exe scripts\smoke.py`); it boots the API on :8123 and exercises every endpoint. `verify_settings.py` prints model/key presence, never the keys.

## Environment and providers

- Root `.env` is the real config; `.env.example` is the template. Settings read root `.env`, then `backend/.env`.
- All provider switches default to `fake`, so the app and tests run with zero keys or infra. Flip one at a time; **restart uvicorn after editing `.env`** — settings and provider factories are `lru_cache`d per process.
- Live keys: `GEMINI_API_KEY` (Decision 1), `NVIDIA_API_KEY` (embeddings), `ANTHROPIC_API_KEY` (Haiku generation). `GEMINI_EMBED_MODEL` is unused; embeddings use `NVIDIA_EMBED_MODEL`.
- Nemotron requires `input_type="passage"` when indexing and `"query"` when searching. The wrong mode fails quietly with worse recall.
- CORS is locked to `WEB_ORIGIN` (default `http://localhost:3000`); change it if the UI runs elsewhere.
- `NEXT_PUBLIC_API_URL` defaults to `http://localhost:8000` and Next inlines it at **build** time. Rebuild after changing it; it is not in server HTML (grep `frontend/.next/static/chunks/app/page-*.js`).
- `frontend` has no lint script; use `npm run typecheck`.

## Database and infra

- `backend/app/core/db.py` accepts a plain `postgresql://…` URL, rewrites it for asyncpg, strips libpq-only params (`sslmode`, `channel_binding`), and disables asyncpg statement caching when the host contains `-pooler` (Neon PgBouncer). Pass the Neon URL as-is; do not hand-edit the driver or re-enable the cache.
- A live Neon Postgres 18.7 + pgvector 0.8.7 and Redis Cloud 8.8 are configured in root `.env` and verified by `verify_infra.py` (schema already created by `init_db.py`). First connect is slow: Neon cold ~4–5 s, Redis TLS ~1.5 s — don't diagnose those as failures.
- Schema source of truth is `backend/scripts/init_db.py` (extensions `vector`/`pg_trgm`/`pgcrypto`, tables, HNSW + GIN indexes). It is idempotent. Alembic is installed but has no env/migrations yet — **do not run `alembic upgrade`**.
- Vector columns are `vector(1536)`; keep `EMBEDDING_DIMENSIONS=1536` aligned.
- `app/api/v1/tickets.py` and `app/api/v1/kb.py` still use process-local dict/list stores — restarting loses data. `org_id` columns exist but auth/RLS enforcement does not.
- `/api/v1/health` never touches infra; `/api/v1/health/infra` probes Postgres + Redis and returns 503 if either is down. Unit tests do not need DB/Redis.

## Gotchas

- `scripts/smoke_stack.py` force-kills whatever listens on :3000/:8000 before and after the run. Do not run it if other servers on those ports matter. It expects `backend/.venv`.
- It runs `npm run start`, so `npm run build` must be current after any frontend change.
- Baseline checks (verified 2026-12-08): `ruff check app` passes; `ruff check .` fails with 5 pre-existing E501s in `scripts/init_db.py` + `scripts/smoke.py` and 1 I001 in `tests/test_routing.py`; `mypy app` has 6 pre-existing `dict` type-arg errors. Treat these as baseline, not regressions — do not "fix" them as part of unrelated work.
- `pytest -q` = 11 tests, no network/DB (`tests/test_db.py` covers URL normalisation only). `pytest-asyncio` is in auto mode.
- README's “Week 0 / ~$95/mo” lines are stale; `PLAN.md` §10 has the current ~$31/mo model. Prefer code and scripts over README prose.

Design context: `PLAN.md` §3–§5 (architecture/routing) and §10 (cost); provider details: `backend/README.md`.
