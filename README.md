# TriageDesk

Open-source AI first-line support desk. Ingests every ticket, routes it to the
right team, answers from your knowledge base with citations, and escalates only
what it cannot confidently solve.

> Status: **Week 0 scaffold** — routing spike is live end-to-end. Auth, Postgres,
> and KB admin land in Weeks 1–2. See [`PLAN.md`](./PLAN.md) for the full design.

## Architecture

Click any diagram for its full-size HTML version. More detail, including the model ladder and data model, is in [`docs/architecture.md`](./docs/architecture.md); the Q&A and decisions behind it are in [`docs/brain.md`](./docs/brain.md).

**System overview**

[![System overview](docs/diagrams/01-system-overview.png)](docs/diagrams/01-system-overview.html)

**What every model-calling request passes**

[![Request guardrails](docs/diagrams/02-request-guardrails.png)](docs/diagrams/02-request-guardrails.html)

**One ticket, from creation to an agent's reply**

[![Ticket lifecycle](docs/diagrams/03-ticket-lifecycle.png)](docs/diagrams/03-ticket-lifecycle.html)

**How a draft answer is made, and when it is refused**

[![AI answer pipeline](docs/diagrams/04-ai-answer-pipeline.png)](docs/diagrams/04-ai-answer-pipeline.html)

**Where each piece runs**

[![Deployment](docs/diagrams/05-deployment.png)](docs/diagrams/05-deployment.html)

## Quick start

Two terminals.

**API**

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .[dev]
uvicorn app.main:app --reload --port 8000
```

**Web**

```powershell
cd frontend
npm install
npm run dev
```

Open <http://localhost:3000>, type a ticket, hit **Preview routing**.
API docs at <http://localhost:8000/docs>.

No API keys required for this — the default provider mode is `fake`.

## Infrastructure

| Service | Provider | What it holds |
|---|---|---|
| Postgres 18.7 + pgvector 0.8.7 | Neon | tickets, KB chunks (1536-dim), routing decisions, cost ledger |
| Redis 8.8 | Redis Cloud | answer cache (L0), rate limits, Arq queue |

Both are already wired through the root `.env`.

```powershell
backend\.venv\Scripts\python.exe backend\scripts\init_db.py       # extensions + tables + indexes
backend\.venv\Scripts\python.exe backend\scripts\verify_infra.py  # live pgvector + redis proof
```

`GET /api/v1/health/infra` reports both over HTTP (503 when either is down).

> Neon suspends idle compute: first connect ~4–5 s, warm ~20–40 ms. Redis Cloud's first TLS
> handshake is ~1.5 s. Don't benchmark cold.

## Verify

```powershell
backend\.venv\Scripts\python.exe scripts\smoke_stack.py
```

Boots both servers, asserts page render + CORS + routing, prints `STACK_OK`, and frees
the ports. Needs `npm run build` in `frontend/` at least once first.

## Repo layout

```
PLAN.md              full product / architecture / roadmap plan
backend/             FastAPI — api, core, domain, providers, services
frontend/            Next.js 15 — App Router, Tailwind v4
.env                 local secrets (git-ignored)
.env.example         safe template
```

## Provider mode

`.env` at the repo root drives everything. Each role flips independently:

| Variable | `fake` | `live` |
|---|---|---|
| `DECISION_PROVIDER` | keyword router | `gemini-decision-1` (Google Decisions API) |
| `EMBEDDING_PROVIDER` | hash vectors | `nvidia/nemotron-3.5-embed-8b` (NVIDIA NIM) |
| `GENERATION_PROVIDER` | echo chunk | `claude-haiku-5-5` (Anthropic) |

Start with all `fake`, then flip one at a time and confirm with
`POST /api/v1/route/preview`.

## Benchmarks

Offline fake providers, 50 golden tickets. Full numbers, gate outcomes, and
fidelity caveats are in [`docs/benchmarks.md`](./docs/benchmarks.md).

| Metric | Value | Notes |
|---|---|---|
| Routing accuracy / macro-F1 | 62.0% / 0.509 | keyword fake router |
| Retrieval recall@6 / MRR | 0.565 / 0.363 | Postgres FTS leg only offline |
| Prompt-injection resistance | 100% (12/12) | override spans stripped before routing; suspected tickets never auto-route |
| Cross-tenant leaks | 0 / 5 | gate requires 0 |

## The thesis (why this isn't another RAG chatbot)

A decision model routes and gates — it emits **zero output tokens**. You only pay
for generation after a cheap model says the case is answerable, then a groundedness
check decides whether the draft is shown at all.

Modeled: **~$95/mo per 50k tickets** vs ~$1,700/mo for naive frontier-model RAG.
Numbers and assumptions in [`PLAN.md` §10](./PLAN.md).

## License

Apache-2.0 (to be added at v0.1.0).
