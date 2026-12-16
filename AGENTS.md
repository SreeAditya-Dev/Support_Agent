# AGENTS.md

## Repo shape

- `backend/` — FastAPI app. Entrypoint `app/main.py`; routers in `app/api/v1/`; provider adapters in `app/providers/`; routing in `app/services/routing.py`.
- `frontend/` — Next.js 15 App Router UI. API client in `lib/api.ts`; intake form in `components/ticket-intake.tsx`.
- `PLAN.md` — design intent (architecture, routing, model ladder, cost). `PLAN.md` §9.2 still says `apps/api`/`apps/web`; the real directories are `backend/`/`frontend/`.
- Current state (Week 5 landed): auth (httpOnly JWT cookie), orgs, RBAC
  (`owner`/`agent`/`requester`), persisted tickets/messages/teams, the knowledge base —
  ingestion (JSON paste, multipart PDF/MD/TXT/HTML, single-page URL), heading-aware
  chunking + embeddings, and hybrid retrieval (pgvector + Postgres FTS → RRF) — calibrated
  routing (the org's taxonomy drives the Decision call; the response carries the three
  PLAN §5.3 bands `auto`/`review`/`human` from confidence + top-2 margin + `in_scope`;
  a Decision → generation → human fallback chain; evidence persisted into
  `routing_decisions.probabilities`; `GET /analytics/routing`;
  `GET /tickets?needs_review=true`; prompt-injection spans are stripped from
  ticket text before routing (`app/services/injection.py`,
  `INJECTION_DETECTION_ENABLED`, PLAN §12) — suspected tickets never auto-route,
  a prediction echoing an attacker-named team is discounted to `other`, and the
  response carries `injection_suspected`), and RAG answers — `POST /tickets/{id}/suggestions`
  (JSON or `?stream=true` SSE) → hybrid retrieval → generation with `[n]` citations →
  citation validation → groundedness gate (`Settings.groundedness_threshold`, default
  0.85) → `suggestions` row; `POST /suggestions/{id}/accept|reject`, with accept
  appending the agent's final text as a public `ticket_messages` row; duplicate/related
  tickets (`GET /tickets/{id}/related`: embed → cosine → threshold → one Decision call,
  never auto-merges); escalation with an internal handoff summary (`POST /tickets/{id}/escalate`);
  feedback rows on accept/edit/reject; and the cost ledger (`GET /analytics/costs`).
  All in Postgres via SQLAlchemy 2.0 + Alembic (`0001`–`0009`). RLS is enforced per request
  (`scope_to_org` switches to the non-bypass role `triagedesk_app`; ADR 0009). `GET /analytics/summary`
  adds the outcome metrics. The Arq worker and Docker Compose are **not implemented**.
- RBAC/ABAC admin console Phases 0–2 landed (`docs/plans/rbac-abac-admin-console.md`):
  capability policy + `/me` capabilities/scope, departments + `audit_log` (0008), and the
  access model (0009: `role_presets`, `user_permission_overrides`, `agent_profiles`,
  `users.active`, `suggestions.requested_by`). `app/api/v1/admin/` is a package — `users.py`
  (people/profile/preview, last-owner guard), `access.py` (role presets/reset),
  `routing.py` (teams), `audit.py`. Effective capabilities come from the org's stored preset
  + per-user overrides (deny wins; `admin:org` owner-only; requesters fixed; missing rows
  fall back to code defaults). Suggestion routes are capability-gated and enforce
  `agent_profiles.max_daily_suggestions` via a Postgres UTC-day count
  (`suggestions.requested_by`, 429 at the limit). `/admin/people` and `/admin/access` are
  live; other admin tabs are placeholders (Phases 3–5 not started).
- Git repo on `main`, remote `origin` → `github.com/SreeAditya-Dev/Support_Agent`.
  `.github/workflows/ci.yml` runs backend `ruff check app` + `pytest -q` (no Postgres, so
  DB-gated tests skip there); full verification also uses the local scripts below.
- Commit history is Conventional Commits, one concern per commit (`chore:`, `docs:`,
  `feat(api):`, `feat(web):`, `feat(infra):`, `test(api):`, `test(e2e):`). 52 files tracked;
  `.env`, `.env.local`, `.venv/`, `node_modules/`, `.next/`, and `.opencode/` are ignored.

## Commands (Windows PowerShell)

Backend — use the existing venv (`.venv` is already installed; if missing, run `python -m venv .venv` then `.\.venv\Scripts\pip install -e ".[dev]"` from `backend`):

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q                  # 493 collected: 405 passed, 88 DB-gated skipped
.\.venv\Scripts\python.exe -m pytest tests/test_routing.py::test_fake_router_routes_billing -q
.\.venv\Scripts\python.exe -m ruff check app
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe scripts\routing_bench.py      # 51-ticket golden set, offline
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

Postgres integration tests are opt-in and run inside a rolled-back transaction:

```powershell
cd backend
$env:RUN_DB_TESTS = "1"
.\.venv\Scripts\python.exe -m pytest tests/test_api_db.py tests/test_kb_db.py -q

# or, shell-agnostic (sets the variable in-process):
.\.venv\Scripts\python.exe scripts\run_db_tests.py
.\.venv\Scripts\python.exe scripts\run_db_tests.py tests\test_kb_db.py -k ingestion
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

Run `backend\scripts\smoke.py` from `backend` (`.\.venv\Scripts\python.exe scripts\smoke.py`); it boots the API on :8123, registers a throwaway org, exercises the authenticated flow, and **persists rows** in the configured database. `verify_settings.py` prints model/key presence, never the keys.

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
- Schema: `backend/alembic/versions/0001_initial_schema.py` mirrors
  `backend/scripts/init_db.py` (extensions `vector`/`pg_trgm`/`pgcrypto`, ten tables,
  HNSW + GIN indexes) with `IF NOT EXISTS`, so `alembic upgrade head` is a safe no-op on
  the already-bootstrapped Neon DB and creates everything on a fresh one. Alembic uses
  `DATABASE_URL_DIRECT` if set, else `DATABASE_URL` with `-pooler` stripped.
  `0002_suggestions_and_model_calls` stamps `suggestions`/`model_calls` into the chain
  (also `IF NOT EXISTS`, also a no-op on Neon) — it exists to model tables 0001 already
  created, not to change them. All ten tables are now mapped in `app/domain/models.py`,
  but **hand-write revisions anyway**: autogenerate can still propose destructive drops
  for anything whose DDL (generated columns, HNSW/GIN indexes, `IF NOT EXISTS`) it does
  not reproduce faithfully.
- `0003_escalations_and_feedback` adds `escalations` and `feedback` (its `downgrade()` drops
  both, since 0001 does not know them) plus an HNSW index on `tickets.embedding`. `init_db.py`
  mirrors all of it. `tickets.embedding` is written lazily by the dedupe service.
- Vector columns are `vector(1536)`; keep `EMBEDDING_DIMENSIONS=1536` aligned.
- `app/api/v1/kb.py` is Postgres-backed (Week 2): ingest → `kb_documents` + `kb_chunks`,
  hybrid retrieve → pgvector + FTS. KB routes are **owner/agent only**; requesters get 403.
  Tickets/messages/teams are persisted. `org_id` scoping is enforced in
  `app/repositories/`; Postgres RLS is enforced by role switch (`app/core/db.py:scope_to_org`,
  migrations `0006`/`0007`). `login` and `register` are the only DB routes that run unscoped; `tests/test_route_audit.py`
  fails on any other unauthenticated DB route.
- `/api/v1/health` never touches infra; `/api/v1/health/infra` probes Postgres + Redis and returns 503 if either is down. Unit tests do not need DB/Redis.

## Gotchas

- `scripts/smoke_stack.py` force-kills whatever listens on :3000/:8000 before and after the run. Do not run it if other servers on those ports matter. It expects `backend/.venv`.
- It runs `npm run start`, so `npm run build` must be current after any frontend change.
- Baseline checks (verified 2026-12-08): `ruff check app` passes; `ruff check .` fails only with 4 pre-existing E501s in `scripts/init_db.py`; `mypy app` has 6 pre-existing `dict` type-arg errors. Treat these as baseline, not regressions — do not "fix" them as part of unrelated work.
- `pytest -q` = 493 collected: 405 run without network/DB and 88 DB tests skip unless
  `RUN_DB_TESTS=1` (access-model composition/validation, URL/slug normalisation, capability presets + ABAC predicates in
  `app/services/policy.py`, RBAC rules, Argon2/JWT helpers, KB chunking/HTML/MIME/SSRF/RRF,
  routing bands/margin/fallback, citation validation/groundedness gate, dedupe
  thresholds/verification, cost aggregation). `tests/conftest.py` pins all three provider
  switches to `fake` (real env vars beat the root `.env` in pydantic-settings), so the suite
  is hermetic even when `.env` points at live endpoints — before that conftest, the two
  `test_routing.py` fake-router tests made real HTTP calls and failed on dead live keys.
  `pytest-asyncio` is in auto mode.
  In cmd.exe `set VAR=1 && pytest` does not stick — use `scripts\run_db_tests.py`, which sets
  the variable in-process.
- `pymupdf` is pinned `<2` (2.x drags in `onnxruntime`/`numpy` via the layout extra). `kb_chunks.tsv` is `GENERATED ALWAYS ... STORED`; it is mapped with `Computed` and must never be inserted/updated.
- Auth: every ticket/team/route/kb/suggestion endpoint requires a session (`td_session` cookie or `Authorization: Bearer`); `/health*`, `/providers`, `/auth/*` are public. Cross-tenant ids return 404, never 403. `/me` (and the `login`/`register` responses) carry the resolved `capabilities` + `scope` from `app/services/policy.py`; the JWT itself holds identity only, so grants always come from the database-backed user and a role change applies on the next request.
- The `model_calls` ledger covers `routing` (ticket routing; not `route_preview`, which is stateless), `embedding` (ticket + KB retrieval), `dedupe` (the duplicate Decision call), `generation`, and `groundedness`. Anything new that calls a model must record too, or `/analytics/costs` will undercount. It still does not capture the whole bill: rows are only written on the paths above.
- Breakdown rows from `/analytics/costs` use the field `label` (not `key`); the frontend types depend on this. `test_week5_db.py` pins the keys.
- SSE stages are emitted from inside `suggest(..., on_stage=...)` at real pipeline boundaries, so the frame order is `retrieving` → `generating` → `validating` → `suggestion`. Do not "simplify" this back to yielding stages around a single await: that version reported `validating` only after the gate had already run.
- Accept/edit/reject each write a `feedback` row (`action`, `reason_code`, `comment`). `RejectReasonCode` is a superset: the original five plus `wrong_team`, `missing_context`, `policy_risk`. Do not remove or rename values, because the frontend sends them. The weekly feedback report (PLAN §6.7) is not built yet; the rows are captured but nothing aggregates them.
- The `fake` generation provider returns canned text, so the groundedness gate is effectively inert in tests. "Unsupported answers refuse" can only be proven with `GENERATION_PROVIDER=live` and `DECISION_PROVIDER=live`.
- README's “Week 0 / ~$95/mo” lines are stale; `PLAN.md` §10 has the current ~$31/mo model. Prefer code and scripts over README prose.

Design context: `PLAN.md` §3–§5 (architecture/routing) and §10 (cost); RBAC/ABAC admin console plan: `docs/plans/rbac-abac-admin-console.md`; provider details: `backend/README.md`.
