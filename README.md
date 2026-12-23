# TriageDesk

Open-source, multi-tenant AI first-line support desk that routes tickets with a zero-output-token decision model, drafts citation-backed replies from your knowledge base, and escalates anything it cannot ground.

[![CI](https://github.com/SreeAditya-Dev/Support_Agent/actions/workflows/ci.yml/badge.svg)](https://github.com/SreeAditya-Dev/Support_Agent/actions/workflows/ci.yml)

**Status:** `v0.1.0` — actively developed (`backend` API, `frontend` Next.js 15 UI, Arq worker, 13 Alembic migrations with Postgres RLS, 7-tab RBAC/ABAC admin console, and offline/DB CI eval gates). **License:** Apache-2.0 intended per [ADR 0007](docs/adr/0007-apache-2-0.md) (`LICENSE` file not yet added at repo root).

> [!IMPORTANT]
> **Self-host Docker caveat:** `infra/compose.selfhost.yml` and `infra/docker-compose.yml` are currently out of sync with the codebase (`frontend/Dockerfile` and `infra/migrations/` are absent, and several env var names are stale). Use the local run instructions below until Compose is updated.

## Why TriageDesk

Most AI support desks send every ticket straight to a frontier generative model. TriageDesk puts a cheap **decision model** (zero output tokens) and hybrid retrieval in front of generation, then runs a **groundedness gate** before showing a draft to an agent.

- **Cost-gated cascade:** Modeled at **~$31.29/month** (~$0.00063/ticket) for 50k tickets/month versus **~$1,700/month** sending every ticket to `gemini-4-carbon` (~98% modeled reduction; assumptions in [docs/benchmarks.md](docs/benchmarks.md#2-cost-model)).
- **Refuses instead of inventing:** Drafts with missing citations or groundedness below `GROUNDEDNESS_THRESHOLD` (default `0.85`) are withheld and escalated rather than shown as answers. Every accepted draft is reviewed by an agent before reaching the requester.
- **Multi-tenant isolation in Postgres:** Row-Level Security (`scope_to_org` switches to the non-bypass `triagedesk_app` role) isolates org data in SQL before ranking, fusion, or listing. Cross-tenant IDs return `404`, never `403`.
- **Runs offline out of the box:** All three provider roles default to `fake` adapters so you can run the API, UI, tests, and routing evals without API keys.
- **What it deliberately does not do:** It does not auto-send AI drafts to customers without agent acceptance, does not auto-merge duplicate tickets, and does not bundle a Kubernetes/Helm chart or SSO yet. If you want a hosted turnkey helpdesk with zero infra to operate, use a commercial SaaS desk instead.

## Quick start

### Prerequisites

- **Python** `>=3.12`
- **Node.js** and `npm` (tested with Node 24 for Next.js 15 / React 19)
- **PostgreSQL** `15+` with `pgvector` (e.g. Neon or local `pgvector/pgvector:pg17`)
- **Redis** `7+` (optional for basic unit tests; used for rate limiting, health check, and Arq worker queue)

### 1. Configure environment

```bash
cp .env.example .env
```

Set at minimum `DATABASE_URL`, `REDIS_URL`, and a strong `SECRET_KEY`. Outside `APP_ENV=development`, the API also requires `CREDENTIALS_ENCRYPTION_KEY` (generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`). All provider switches default to `fake`, so **no LLM API keys are required** to boot.

### 2. Migrate and start the API

From `backend/`:

```bash
# macOS / Linux
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

```powershell
# Windows PowerShell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

Optional: seed the demo tenant (`admin@acme.test`, `agent@acme.test`, `user@acme.test`; passwords in `.env.example`):

```bash
python scripts/seed_demo.py
```

### 3. Start the web app

In a second terminal, from `frontend/`:

```bash
npm install
cp .env.local.example .env.local
npm run dev
```

Open <http://localhost:3000> (redirects to `/login` to sign in or create an organization). API docs are at <http://localhost:8000/docs>, liveness at `/api/v1/health`, and dependency readiness at `/api/v1/health/infra` (`503` if Postgres or Redis is down).

### 4. Optional: background triage worker

If you want `POST /api/v1/tickets` auto-triage to run off the API process, start the Arq worker from `backend/` with the same `.env` (including `CREDENTIALS_ENCRYPTION_KEY`):

```bash
python -m arq app.worker.WorkerSettings
```

When no worker heartbeat is present in Redis, the API falls back to running triage inline so tickets never stall. On Windows, set `PYTHONUTF8=1` to avoid a console-encoding log error.

## Features

| Area | Implemented in `v0.1.0` |
|---|---|
| Auth & tenancy | httpOnly JWT session cookie (`td_session`, Argon2 passwords), org registration, Postgres RLS across tenant tables (`0001`–`0013`) |
| RBAC / ABAC admin | Capability policy, department scope tree, role presets, per-user overrides, daily suggestion caps, audit log, 7 admin routes (`/admin`, `/admin/people`, `/admin/departments`, `/admin/routing`, `/admin/models`, `/admin/access`, `/admin/audit`) |
| Ticket triage | Persisted tickets/messages/teams, optional auto-routing and auto-drafting switches (`PUT /api/v1/admin/auto-triage`), conditional claim (`POST /api/v1/tickets/{id}/claim`), duplicate/related lookup, escalation handoff summaries |
| Knowledge base | Ingestion (JSON paste, multipart PDF/MD/TXT/HTML up to 20 MB, single-page URL with SSRF checks), heading-aware chunking, hybrid retrieval (`pgvector` HNSW + Postgres FTS fused with RRF) |
| AI answers & guardrails | Calibrated routing bands (`auto` / `review` / `human`), SSE-streamed drafts (`retrieving` → `generating` → `validating`), citation checks, groundedness gate, PII redaction, prompt-injection sanitisation, Redis rate limits, request body size limits, monthly budget guard |
| Analytics & ops | Routing health, outcome summary, cost ledger (`GET /api/v1/analytics/costs`), per-org encrypted provider credentials (`CREDENTIALS_ENCRYPTION_KEY`) and model bindings, Arq background worker with inline fallback |

## Architecture

TriageDesk is a **modular monolith**: one FastAPI API process and one optional Arq worker sharing the same `app/` packages, backed by PostgreSQL (`pgvector`) and Redis, with a Next.js 15 App Router frontend talking to `/api/v1/*` via httpOnly cookies.

```text
Requester / Agent
      |
      v
Next.js 15 Web App (frontend/)
      |  httpOnly cookie (td_session)
      v
FastAPI API (backend/)  --->  Model Resolver (DB bindings -> fake)
  |           |                  |-- Decision:  Gemini Decisions / JSON mode
  |           |                  |-- Embedding: NVIDIA Nemotron / Mistral
  |           |                  +-- Generate:  Claude Haiku
  v           v
Postgres    Redis (rate limits,
+ pgvector  Arq queue heartbeat)
  ^
  |
Arq Worker (optional, app.worker.WorkerSettings)
```

[![TriageDesk system overview diagram showing the Next.js web app, FastAPI API, Arq worker, Postgres with pgvector, Redis, and model gateway](docs/diagrams/01-system-overview.png)](docs/diagrams/01-system-overview.html)

Click the image for the interactive HTML version, or open the other diagrams directly:
[Request guardrails](docs/diagrams/02-request-guardrails.html) ·
[Ticket lifecycle](docs/diagrams/03-ticket-lifecycle.html) ·
[AI answer pipeline](docs/diagrams/04-ai-answer-pipeline.html) ·
[Deployment](docs/diagrams/05-deployment.html).
Full prose, data model, and ER diagram live in [docs/architecture.md](docs/architecture.md).

## Configuration

Settings load from root `.env`, then `backend/.env` (full template in [.env.example](.env.example)).

| Switch | `fake` (default) | `live` |
|---|---|---|
| `DECISION_PROVIDER` | keyword router (offline) | Google Gemini (`GEMINI_DECISION_MODEL`, default `gemini-decision-2`) |
| `EMBEDDING_PROVIDER` | hash vectors (offline) | `EMBEDDING_VENDOR=nvidia` (`nvidia/nemotron-3.5-embed-8b`) or `mistral` (`mistral-embed`) |
| `GENERATION_PROVIDER` | canned chunk echo (offline) | Anthropic Claude (`ANTHROPIC_MODEL`, default `claude-haiku-5-5`) |

> [!NOTE]
> **Per-org credentials beat `.env`:** For authenticated org traffic, `app/providers/resolver.py` resolves active models from the database (`model_bindings` + encrypted `provider_credentials`) configured under `/admin/models`. It never silently falls back to `.env` keys for an org. Only DB-less scripts and offline benchmarks read `.env` directly. Key rotation is documented in [docs/runbooks/key-rotation.md](docs/runbooks/key-rotation.md).

> [!WARNING]
> **Restart after editing `.env`**, and **reindex after changing embedding models**: call `POST /api/v1/kb/documents/reindex-all` (owner) and run `python scripts/reembed_tickets.py --org-slug <slug>`. `mistral-embed` (1024 dims) is zero-padded to `EMBEDDING_DIMENSIONS` (`1536`); Nemotron requires `input_type="passage"` on ingest and `"query"` on search.

## Verification and evals

GitHub Actions ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs three jobs on every push to `main` and pull request: `ruff check app` + offline `pytest`, the offline eval gate (`--quick --limit 50`), and Postgres RLS + full eval gates against `pgvector/pgvector:pg17`.

Run the same checks locally:

```bash
# Backend lint + offline unit tests (no DB/Redis/API keys needed)
# Verified baseline: 585 passed, 107 DB-gated skipped
cd backend
ruff check app
pytest -q

# Opt-in Postgres integration tests (inside rolled-back transactions)
python scripts/run_db_tests.py

# Live Postgres + pgvector + Redis connectivity check
python scripts/verify_infra.py

# Offline eval gate (routing + prompt injection, no DB)
python -m evals.run_eval --quick --limit 50

# Frontend typecheck and production build
cd ../frontend
npm run typecheck
npm run build
```

Load tests live in [infra/k6/load_test.js](infra/k6/load_test.js) and [backend/loadtest/tickets.k6.js](backend/loadtest/tickets.k6.js).

> [!CAUTION]
> `scripts/smoke_stack.py` force-kills whatever is listening on ports `3000` and `8000`, requires a fresh `frontend` `npm run build`, and persists a `smoke-stack-*` org row in the configured database. Only run it when those ports are free.

## Benchmarks and cost model

Offline fake-provider baseline measured **2026-12-11** on 50 golden tickets (`backend/evals/reports/eval_report_20261211_210306.json`), with CI baseline pinned in [backend/evals/baseline.json](backend/evals/baseline.json). Full metrics, gates, and cost assumptions are in [docs/benchmarks.md](docs/benchmarks.md).

| Metric | Value | Notes |
|---|---|---|
| Routing accuracy / macro-F1 | `62.0%` / `0.5043` | keyword fake router (`0.5085` after Week 7A sanitiser) |
| Retrieval `recall@6` / MRR | `0.5652` / `0.3630` | Postgres FTS leg only offline (hash embeddings are uncorrelated) |
| Prompt-injection resistance | `100%` (12/12) | pre-routing span stripping + human review cap (offline fake) |
| Cross-tenant leaks | `0 / 5` | CI gate blocks merge on any leak |
| Answer hallucination rate | `2.0%` | offline fake; `FakeDecisionProvider` caps groundedness at `0.82` < `0.85` |

These offline figures prove pipeline wiring and safety invariants, not live model quality. Pass `--live` to `python -m evals.run_eval` to benchmark configured live providers at real API cost.

## Documentation and layout

```text
backend/        FastAPI API, Arq worker, SQLAlchemy 2.0 + Alembic (0001-0013), evals, tests
frontend/       Next.js 15 App Router UI (inbox, KB, analytics, 7-tab admin console)
docs/           Architecture, benchmarks, ADRs (0001-0013), plans, runbooks, diagrams
infra/          Caddyfile, k6 load test, draft Compose files (see caveat above)
scripts/        smoke_stack.py (full-stack smoke test)
.env.example    Environment variable template
```

| Read next | Purpose |
|---|---|
| [docs/architecture.md](docs/architecture.md) | System diagram, model ladder, thresholds, tables, ER diagram |
| [docs/benchmarks.md](docs/benchmarks.md) | Full eval report, CI gates, modeled cost breakdown, caveats |
| [docs/runbooks/key-rotation.md](docs/runbooks/key-rotation.md) | Rotating `CREDENTIALS_ENCRYPTION_KEY` safely |
| [docs/plans/rbac-abac-admin-console.md](docs/plans/rbac-abac-admin-console.md) | Capability policy, department scope, per-org model config design |
| [docs/adr/](docs/adr/) | Architecture decision records (`0001`–`0013`) |
| [docs/brain.md](docs/brain.md) | Q&A and design rationale |
| [PLAN.md](PLAN.md) · [SPEC.md](SPEC.md) | Original product plan and specification |
