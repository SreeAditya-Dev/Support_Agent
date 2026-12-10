# Deployment — TriageDesk

Two deployment paths are supported:

1. **Self-host demo** (no cloud account needed): `docker compose --profile selfhost up`
   — runs Postgres + pgvector, Redis, MinIO, API, web, and worker locally with a
   seeded demo tenant ("Acme Cloud").
2. **Neon managed Postgres** (recommended production): connect the app to Neon
   via `DATABASE_URL`, run migrations, then seed.

---

## 1. One-command demo (self-host)

From the repo root:

```powershell
# Clone (if not already)
git clone https://github.com/SreeAditya-Dev/Support_Agent.git
cd Support_Agent

# Copy env template
cp .env.example .env   # edit if you want to flip providers to live

# Build and start everything with the self-host profile
docker compose --profile selfhost up --build
```

What this gives you:

- Postgres 17 + pgvector (`db` service on :5432)
- Redis (`redis` on :6379)
- MinIO (`minio` on :9000, console on :9001)
- FastAPI API (`api` on :8000)
- Next.js web app (`web` on :3000)
- Arq worker (`worker`)
- Caddy reverse proxy (`caddy` on :80/:443)
- A **seeded demo tenant** "Acme Cloud" with ~30 KB articles, ~200 historical
  tickets, and 3 users:
  - `admin@acme.test` / `agent@acme.test` / `user@acme.test`
  - (seeded passwords are in `.env.example` — demo only, not production)

All providers run in `fake` mode by default, so **no API keys are required** for
the demo. Open `http://localhost:3000` and log in.

To stop:

```powershell
docker compose --profile selfhost down
```

To wipe volumes and start fresh:

```powershell
docker compose --profile selfhost down -v
```

---

## 2. Neon path (recommended production)

Neon is the default managed Postgres. It provides branching (branch-per-PR CI),
point-in-time restore, scale-to-zero, and connection pooling.

### 2.1 Prerequisites

- A Neon project and database
- The pooled connection string (ends in `-pooler`) for the app; the direct
  (non-`-pooler`) string for migrations
- `DATABASE_URL` set in root `.env` (or `backend/.env`)

### 2.2 Bootstrap

```powershell
# From the repo root
cd backend

# Set DATABASE_URL to your Neon pooled string (edit .env first)
$env:DATABASE_URL = "postgresql://...-pooler..."

# Run migrations (use the direct URL for Alembic)
.\.venv\Scripts\python.exe -m alembic upgrade head

# Seed the demo tenant
.\.venv\Scripts\python.exe scripts\seed_demo.py
```

`alembic upgrade head` is a safe no-op on an already-bootstrapped Neon DB
(both `0001` and `0002` use `IF NOT EXISTS`). On a fresh database it creates
all ten tables, HNSW + GIN indexes, and the `vector`/`pg_trgm`/`pgcrypto`
extensions.

### 2.3 Start the app

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

Flip providers to live by editing `.env` and restarting uvicorn (settings and
provider factories are `lru_cache`d per process):

```
DECISION_PROVIDER=live
EMBEDDING_PROVIDER=live
GENERATION_PROVIDER=live
```

Then start the worker for background jobs (ingestion, embedding, evals):

```powershell
# Worker entry point (Arq)
.\.venv\Scripts\python.exe -m arq app.worker.settings
```

---

## 3. Environment variables

Settings read root `.env`, then `backend/.env`. All provider switches default to
`fake`, so the app runs with zero keys.

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | (required for Neon path) | Pooled Postgres connection string (Neon `-pooler` or local `db:5432`) |
| `DATABASE_URL_DIRECT` | `DATABASE_URL` with `-pooler` stripped | Direct Postgres URL for Alembic / `pg_dump` / `CREATE INDEX CONCURRENTLY` |
| `REDIS_URL` | `redis://redis:6379/0` | Redis for queue, cache, rate limit |
| `MINIO_ENDPOINT` | `minio:9000` | MinIO / S3 endpoint |
| `MINIO_ACCESS_KEY` | `minioadmin` | MinIO access key |
| `MINIO_SECRET_KEY` | `minioadmin` | MinIO secret key |
| `MINIO_BUCKET` | `triagedesk` | MinIO bucket name |
| `MINIO_SECURE` | `false` | Use HTTPS for MinIO |
| `WEB_ORIGIN` | `http://localhost:3000` | CORS origin for the web app |
| `NEXT_PUBLIC_API_URL` | `http://localhost:8000` | API base URL baked into the frontend at build time |
| `JWT_SECRET` | `dev-secret-change-in-production` | JWT signing secret (httpOnly cookie auth) |
| `DECISION_PROVIDER` | `fake` | `fake` \| `live` (Gemini Decisions) |
| `EMBEDDING_PROVIDER` | `fake` | `fake` \| `live` (NVIDIA Nemotron) |
| `GENERATION_PROVIDER` | `fake` | `fake` \| `live` (Anthropic Claude) |
| `GEMINI_API_KEY` | (unset) | Google Gemini API key (Decision 1) |
| `ANTHROPIC_API_KEY` | (unset) | Anthropic API key (Claude Haiku) |
| `NVIDIA_API_KEY` | (unset) | NVIDIA API key (Nemotron embeddings) |
| `EMBEDDING_DIMENSIONS` | `1536` | Vector dimension (Nemotron native 4,096 → 1,536) |
| `GROUNDEDNESS_THRESHOLD` | `0.85` | Groundedness gate threshold |

**Restart uvicorn after editing `.env`** — settings and provider factories are
`lru_cache`d per process.

No secrets are required for demo mode (`fake` providers). Real mode needs
`GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `NVIDIA_API_KEY`, and `DATABASE_URL`.

---

## 4. Production sizing notes

### 4.1 Neon

| Tier | Use case | Approx. cost |
|---|---|---|
| Free | Demo / eval only | $0 (1 GB storage, 100 CU-hours/mo, 5 GB egress) |
| Launch | Small production DB | ~$15–22/mo (compute $0.106/CU-hour, storage $0.35/GB-month) |

Throughput target: 50k tickets/month per instance; 1M KB chunks needs a paid
Neon plan (~6 GB of vectors + HNSW overhead). 100 tenants on one Postgres is
the design target.

Disable scale-to-zero on Launch for latency-critical production (cold starts are
a few hundred ms). Neon PITR gives RPO ≤ 1 h (6 h Free window, 7–30 days paid);
RTO target is 4 h. Take nightly logical dumps (`pg_dump`) for provider
portability.

### 4.2 Self-host profile

The `compose.selfhost.yml` profile runs Postgres + pgvector, Redis, and MinIO
entirely on your hardware. Infra cost is $0 but adds ops time (upgrades,
backups, PITR). Use this for air-gapped or privacy-constrained deployments.

### 4.3 Cost model (modeled)

At 50k tickets/month with the model cascade (PLAN §10):

| Stage | Monthly cost |
|---|---|
| Routing (gemini-decision-1) | $3.00 |
| Ingest embeddings (Nemotron, NIM dev tier) | $0.00 |
| Query embeddings (Nemotron, NIM dev tier) | $0.00 |
| AI answers (Haiku 5.5) | $20.48 |
| Hard cases (Haiku 5.5 high effort) | $3.58 |
| Escalation summaries (Haiku 5.5) | $4.23 |
| Local reranker (self-hosted) | $0 |
| **Total** | **≈ $31.29/mo** |

≈ $0.00063 per ticket. Naive baseline (every ticket to gemini-4-carbon):
~$1,700/mo. Modeled reduction: ~98%.

### 4.4 Verification

```powershell
# Backend unit tests (no network/DB)
cd backend
.\.venv\Scripts\python.exe -m pytest -q

# Lint + typecheck
.\.venv\Scripts\python.exe -m ruff check app

# DB integration tests (opt-in, rolled-back transaction)
$env:RUN_DB_TESTS = "1"
.\.venv\Scripts\python.exe scripts\run_db_tests.py

# Infra round-trip (Postgres + pgvector + Redis)
.\.venv\Scripts\python.exe scripts\verify_infra.py

# Full stack smoke (needs a current npm run build)
.\.venv\Scripts\python.exe scripts\smoke_stack.py
```
