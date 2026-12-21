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
  All in Postgres via SQLAlchemy 2.0 + Alembic (`0001`–`0013`). RLS is enforced per request
  (`scope_to_org` switches to the non-bypass role `triagedesk_app`; ADR 0009). `GET /analytics/summary`
  adds the outcome metrics. Docker Compose is **not implemented**; the Arq worker is (below).
- **Auto-triage** (two owner switches, `organizations.settings["auto_routing"]` and
  `["auto_draft"]`, both default off; legacy `auto_triage` bool = both on; `PUT /admin/auto-triage`
  `{routing, draft}`, shown on `/admin`). `POST /tickets` schedules `app/services/auto_triage.py`
  as a FastAPI background task (no worker exists). `routing` → Decision assigns the team and its
  department. `draft` → a knowledge draft for the agent (system run: `requested_by=None`; knowledge
  limited to org-wide plus the ticket's own department, never restricted, since the stored draft is
  shown to every agent who can open the ticket — see `auto_triage.draft_scope`). Draft runs after
  routing only when routing is on and confident; with routing off it runs on the unrouted ticket
  (org-wide knowledge only). No automatic escalation: an unsupported answer leaves no draft
  (`NO_DRAFT`). Both off → nothing runs; agents claim tickets (`PATCH assignee_id`,
  `GET /tickets?unassigned=true`). Stage 1 and stage 2 commit separately because `_safe_suggest`
  rolls back; a failure only leaves the ticket for an agent and never fails ticket creation.
  `POST /tickets/{id}/route` shares `auto_triage.route_and_assign`.
- RBAC/ABAC admin console **complete, Phases 0–5** (`docs/plans/rbac-abac-admin-console.md`):
  capability policy + `/me` capabilities/scope, departments + `audit_log` (0008), the
  access model (0009: `role_presets`, `user_permission_overrides`, `agent_profiles`,
  `users.active`, `suggestions.requested_by`), and provider/model configuration
  (0010–0012: `provider_credentials`, `model_bindings`, RLS on both).
  `app/api/v1/admin/` is a package — `users.py` (people/profile/preview, last-owner guard),
  `access.py` (role presets/reset), `routing.py` (teams), `models.py` (providers, bindings,
  discovery, budget), `overview.py`, `audit.py`; departments live in
  `app/api/v1/departments.py:admin_router`. Effective capabilities come from the org's stored
  preset + per-user overrides (deny wins; `admin:org` owner-only; requesters fixed; missing
  rows fall back to code defaults). Suggestion routes are capability-gated and enforce
  `agent_profiles.max_daily_suggestions` via a Postgres UTC-day count
  (`suggestions.requested_by`, 429 at the limit). All seven admin tabs are live
  (`/admin`, `/admin/people`, `/admin/departments`, `/admin/routing`, `/admin/models`,
  `/admin/access`, `/admin/audit`). Decisions are recorded in ADRs 0010–0013; key rotation
  in `docs/runbooks/key-rotation.md`.
- Models and keys are resolved per org and purpose through `app/providers/resolver.py` from the
  **database only** (`model_bindings` + `provider_credentials`); `.env` keys/models are never
  used for an org. Cached on `(org_id, purpose, model_config_version)` with a 60 s TTL. Any
  credential/binding write bumps `organizations.settings.model_config_version`. Fallback is one
  level and never chained. If the binding's credential is deleted, disabled or unreadable, or
  the purpose has no binding while its `*_PROVIDER` switch is `live`, `resolve` raises
  `ModelBindingError` (HTTP 503 with a plain message). The `fake` switch (tests/demos) still
  yields the offline fake. Only callers with no DB session (scripts, `routing_bench`) read `.env`. `GET /admin/model-bindings/problems` feeds a toast
  shown to `admin:models` holders once per login (`binding-problems-notice.tsx`).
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
.\.venv\Scripts\python.exe -m pytest -q                  # 582 collected: 481 passed, 101 DB-gated skipped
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
- Live keys: `GEMINI_API_KEY` (Decision 1), `ANTHROPIC_API_KEY` (Haiku generation), and for embeddings either `NVIDIA_API_KEY` or `MISTRAL_API_KEY`, chosen by `EMBEDDING_VENDOR=nvidia|mistral` (applies when `EMBEDDING_PROVIDER=live`). `GEMINI_EMBED_MODEL` is unused; the model comes from `NVIDIA_EMBED_MODEL` / `MISTRAL_EMBED_MODEL`.
- **Switching the embedding model changes the vector space.** `mistral-embed` returns 1024 dims; `MistralEmbeddingProvider` zero-pads to `EMBEDDING_DIMENSIONS` (1536), which leaves cosine similarity exactly unchanged and needs no migration. After any switch, re-embed: `POST /kb/documents/reindex-all` (owner) for knowledge, and `python scripts\reembed_tickets.py --org-slug <slug>` for tickets. Duplicate detection only compares tickets embedded by the *current* model (`tickets.embedding_model`), so un-reindexed tickets silently drop out of "related" until re-embedded. Retrieval does **not** filter by model: stale chunks rank badly, so reindex. `/admin/model-bindings/embedding/impact` only sees database bindings, not an env switch.
- `CREDENTIALS_ENCRYPTION_KEY` encrypts tenant-supplied provider keys (`provider_credentials`). Comma-separated for rotation: the first key encrypts, every key decrypts. Outside development the app **refuses to start** without it; in development it generates an ephemeral key and tags rows `key_version = 0`, which cannot be decrypted after a restart. Never derive it from `SECRET_KEY`. Rotation procedure: `docs/runbooks/key-rotation.md`.
- A key stored through `/admin/providers` beats the env switches for that org (resolver order DB → env → fake), so a live binding overrides `*_PROVIDER=fake` at runtime. Tests stay hermetic because `tests/conftest.py` pins the env switches and the DB layer is not reached.
- Nemotron requires `input_type="passage"` when indexing and `"query"` when searching. The wrong mode fails quietly with worse recall.
- CORS is locked to `WEB_ORIGIN` (default `http://localhost:3000`); change it if the UI runs elsewhere.
- `NEXT_PUBLIC_API_URL` defaults to `http://localhost:8000` and Next inlines it at **build** time. Rebuild after changing it; it is not in server HTML (grep `frontend/.next/static/chunks/app/page-*.js`).
- `frontend` has no lint script; use `npm run typecheck`.

## Database and infra

- `backend/app/core/db.py` accepts a plain `postgresql://…` URL, rewrites it for asyncpg, strips libpq-only params (`sslmode`, `channel_binding`), and disables asyncpg statement caching when the host contains `-pooler` (Neon PgBouncer). Pass the Neon URL as-is; do not hand-edit the driver or re-enable the cache.
- A live Neon Postgres 18.7 + pgvector 0.8.7 and Upstash Redis (TLS) are configured in root `.env` and verified by `verify_infra.py` (schema already created by `init_db.py`). First connect is slow: Neon cold ~4–5 s, Redis TLS ~1.5 s — don't diagnose those as failures.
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
- `pytest -q` = 582 collected: 481 run without network/DB and 101 DB tests skip unless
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
- **Gemini Decision wire format** (verified live, `app/providers/gemini_decision.py`): `gemini-decision-*` is `POST {base}/decisions` with `model`, a plain-string `input` and `questions` in the body (not `models/<id>:decide`, which 404s). Yes/no meanings go inside `criteria` (`true_description`/`false_description`); a top-level `true_description` is a 400. Yes/no answers come back as `noul`, usage as `usage.total_input_tokens`. Thresholds were tuned on Decision 1; the docs say to recalibrate for Decision 2.
- SSE stages are emitted from inside `suggest(..., on_stage=...)` at real pipeline boundaries, so the frame order is `retrieving` → `generating` → `validating` → `suggestion`. Do not "simplify" this back to yielding stages around a single await: that version reported `validating` only after the gate had already run.
- Accept/edit/reject each write a `feedback` row (`action`, `reason_code`, `comment`). `RejectReasonCode` is a superset: the original five plus `wrong_team`, `missing_context`, `policy_risk`. Do not remove or rename values, because the frontend sends them. The weekly feedback report (PLAN §6.7) is not built yet; the rows are captured but nothing aggregates them.
- The `fake` generation provider returns canned text, so the groundedness gate is effectively inert in tests. "Unsupported answers refuse" can only be proven with `GENERATION_PROVIDER=live` and `DECISION_PROVIDER=live`.
- **Gemini decisions have two wire formats** (`app/providers/gemini_decision.py`). `gemini-decision-*` uses the native `:decide` endpoint (calibrated) but answers 404 on standard keys; every other Gemini model uses `generateContent` in JSON mode (`calibrated=False`, so routing caps it at `review`). `_is_calibrated` therefore depends on the *model id*, not just `kind == "google"`. `gemini-3.5-flash-lite` is verified live (~2-3 s); `gemini-3.5-flash` timed out at 30 s; the 2.5 models are closed to new users. Prices for the 3.5 models are unverified, so they show as `Unpriced` until a binding sets one.
- **Arq worker** (`app/worker.py`, queue code in `app/core/queue.py`; run
  `.\.venv\Scripts\python.exe -m arq app.worker.WorkerSettings` from `backend`). `POST /tickets` calls
  `auto_triage.dispatch`: it enqueues one `triage_ticket` job per ticket (`_job_id=triage:<id>`) **only when
  the worker heartbeat key is present**, else it runs `schedule_inline` (the old in-process task), so a missing
  worker or a Redis outage never stalls triage. `WORKER_MAX_JOBS` (default 5) caps concurrent model calls; an
  in-flight job survives a worker restart (`max_tries=3`). The job still never raises, so provider errors are
  not retried (the ticket is left for an agent). The worker needs the same `.env`, including
  `CREDENTIALS_ENCRYPTION_KEY` (a dev-ephemeral key cannot decrypt rows the API stored). arq 0.28 pins
  `redis<6`, so the client is redis-py 5.x. Polls every 2 s (Upstash bills per command). Tests set
  `TRIAGE_QUEUE_ENABLED=false` in `tests/conftest.py`.
- **Abuse controls** (all on by default; tests switch the limiter off in `tests/conftest.py`):
  - *Rate limits* — fixed-window counters on Redis (`app/core/rate_limit.py`, HTTP side in `app/api/limits.py`):
    login per IP and per e-mail, register per IP, ticket create per user, and `MODEL_SPEND_GUARDS` /
    `KB_WRITE_GUARDS` on every route that reaches a model. 429 carries `Retry-After` + `RateLimit-*`.
    Redis down → **fails open** (logged). `X-Forwarded-For` is ignored unless `TRUSTED_PROXY_HOPS` > 0.
    A new model-calling route must take one of those guard lists, or it is unthrottled and unbudgeted.
  - *Budget* — `enforce_budget` (same guards) raises `BudgetExceededError` → HTTP 402 when
    `settings["budget_enforcement"] == "block"` and month-to-date spend ≥ `model_budget_usd`; auto-triage
    skips the ticket instead. Default mode is `warn`, and **no API or screen sets `block` yet** (DB only).
  - *Body size* — `MaxBodySizeMiddleware` (`app/core/body_limit.py`): 1 MiB, `/api/v1/kb/*` 25 MiB; 413
    before parsing. It sits inside CORS so the 413 still carries CORS headers.
  - *Claiming* — `POST /tickets/{id}/claim` is one conditional `UPDATE … WHERE assignee_id IS NULL`
    (409 if taken). `PATCH assignee_id` stays an explicit reassignment and can overwrite.
  - *Prompt injection* — `sanitise_injection` runs on the routing text **and** on the generation query
    and every KB chunk in `answering.suggest` (the groundedness check sees the cleaned chunks too).
    It folds NFKC / zero-width / Cyrillic look-alikes and has a few multilingual patterns. Still
    pattern-based: paraphrases and most languages get through, so the citation check, the groundedness
    gate and the agent's accept step remain the real defence.
- **Never let a provider key reach a screen.** Google takes its key in the `x-goog-api-key` header (a `?key=` URL leaks it through `httpx` exception text, which is how an API key once appeared in the contract-test dialog). Adapters raise `ProviderUnavailableError` with a status and the provider's own message only, and anything user-visible goes through `app.core.crypto.scrub_secrets`.
- A `ProviderUnavailableError` that escapes a route becomes a JSON 503 via the handler in `app/main.py`; without it the bare 500 skips the CORS middleware and the browser reports a CORS error.
- `validate_base_url` (`app/services/provider_config.py`) is the SSRF guard for custom model endpoints: https-only, DNS resolved once, the resolved IP rejected when private/loopback/link-local/reserved. `http://localhost` is allowed **only** when `APP_ENV=development`. Tests that exercise it must monkeypatch `provider_config._is_dev`, because the root `.env` sets `APP_ENV=development`.
- `tests/test_route_audit.py` now also fails when a new `/admin/*` route lacks a `require_capability` dependency, or when an admin mutation reaches no `audit_repo.record` call. The capability check reads the `required_capabilities` attribute that `app/api/deps.py:require_capability` stamps on its dependency — keep it if you refactor that factory.
- README's “Week 0 / ~$95/mo” lines are stale; `PLAN.md` §10 has the current ~$31/mo model. Prefer code and scripts over README prose.

Design context: `PLAN.md` §3–§5 (architecture/routing), §7 (data model), §8 (API) and §10 (cost);
RBAC/ABAC admin console plan: `docs/plans/rbac-abac-admin-console.md`; the decisions behind it:
ADR 0010 (capabilities + scope), 0011 (departments), 0012 (model bindings), 0013 (key storage);
operations: `docs/runbooks/key-rotation.md`; provider details: `backend/README.md`.
