# Architecture — TriageDesk

This document describes the system architecture of TriageDesk, an open-source AI
first-line support desk. It mirrors **PLAN.md §3 (Architecture)**, **§4 (Model
ladder)**, and **§7 (Data model)**.

## 1. System diagram

The system is a **modular monolith**: one FastAPI API process plus one Arq worker
process, sharing the same domain packages. Microservices add operational cost
with zero benefit at this scale; we split later only if ingestion or eval load
demands it.

```mermaid
flowchart LR
  U[Requester] --> W[Next.js Web App]
  A[Support Agent] --> W
  W -->|same origin via Caddy| API[FastAPI API]

  API --> DB[(Neon Postgres<br/>+ pgvector)]
  API --> R[(Redis: queue, cache, rate limit)]
  API --> S3[(MinIO / S3: attachments, raw docs)]
  API --> G[Model Gateway]

  Q[Arq Worker] --> DB
  Q --> S3
  Q --> G

  G --> D[Gemini Decision 1<br/>route / severity / dedupe / verify]
  G --> E[NVIDIA Nemotron 3.5 Embed 8B<br/>text + document images]
  G --> L[Claude Haiku 5.5<br/>grounded answer]
  G --> F[Claude Haiku 5.5 · high effort<br/>hard cases]
  G -. optional .-> O[Ollama / vLLM<br/>local fallback]

  API --> OBS[OpenTelemetry + Langfuse optional]
  Q --> OBS
```

### 1.1 Network boundary

- `Caddy` terminates TLS and routes `/api/*` to the FastAPI backend and
  everything else to the Next.js frontend, keeping the web app and API on the
  same origin (simplifies cookies and CORS).
- The API never talks to the browser directly; all client traffic flows through
  Caddy.
- Neon Postgres is the default managed database (pooled connection, pgvector).
  The self-host Compose profile (`compose.selfhost.yml`) replaces Neon with a
  local `pgvector/pgvector:pg17` container for air-gapped installs.

---

## 2. Request lifecycle (the cascade)

Every ticket flows through a cost-aware cascade. Cheap decisions run first;
expensive generation only runs when a decision says the case is answerable.
Every arrow is logged: stage, model, tokens, cost, latency, confidence.

```mermaid
flowchart TD
  T[New ticket] --> N[Normalize + language detect + PII redaction]
  N --> DUP{Duplicate or related<br/>ticket?}
  DUP -->|same resolved issue| ANS1[Offer prior accepted answer<br/>with citation]
  DUP -->|no| ROUTE[Route with Decision 1<br/>team + intent + severity]
  ROUTE --> R[Hybrid retrieval<br/>vector + BM25 + rerank]
  R --> GATE{Top result score<br/>and coverage high?}
  GATE -->|yes| ANS2[KB answer / extractive<br/>with citation]
  GATE -->|medium| GEN[Haiku 5.5 grounded answer<br/>citations + refusal option]
  GATE -->|low| ESC[Escalate to human]
  GEN --> CHECK{Groundedness check<br/>all claims supported?}
  CHECK -->|yes| ANS3[Show AI draft<br/>accept / edit / reject]
  CHECK -->|no| ESC
  ANS1 --> FB[Feedback loop]
  ANS2 --> FB
  ANS3 --> FB
  ESC --> HAND[Human handoff<br/>summary + sources + reason]
  HAND --> FB
```

### 2.1 Thresholds and fallback

| Condition | Action |
|---|---|
| `team.confidence ≥ 0.70` and top-2 margin ≥ 0.15 | Auto-route to team |
| `0.50–0.70` | Route to team but flag "needs review" |
| `< 0.50`, `in_scope < 0.8`, or tie | Human triage queue |
| API error / timeout | Claude Haiku 5.5 structured classifier → local classifier → human queue |
| High churn risk or VIP tier | Route + notify senior agent regardless of confidence |

---

## 3. Component responsibilities

| Component | Responsibility |
|---|---|
| `web` (Next.js 15 App Router) | Requester portal, agent inbox, admin UI (KB, teams, analytics, evals) |
| `api` (FastAPI) | Auth, tickets, KB, AI orchestration, analytics, webhooks |
| `worker` (Arq) | Ingestion, embedding, re-index, eval runs, nightly jobs |
| `providers/` | `DecisionProvider`, `EmbeddingProvider`, `GenerationProvider`; Gemini Decisions + Anthropic + NVIDIA NIM + fake |
| `services/routing.py` | Taxonomy, Decision call, thresholds, fallback |
| `services/retrieval.py` | Query build, hybrid search (pgvector + FTS → RRF), rerank, filters |
| `services/answering.py` | Prompting, citations, groundedness gate, refusal |
| `services/dedupe.py` | Related / duplicate candidates + verification |
| `services/cost.py` | Token accounting, per-org budgets, cost per ticket |
| `evals/` | Golden set, metrics, report generation, CI gate |

---

## 4. Model ladder

The model ladder spends tokens only after a cheap decision says the case is
answerable. Most "AI support" projects call a frontier model on every ticket;
this one does not.

| Layer | What runs | Cost | When it wins |
|---|---|---|---|
| L0 | Exact FAQ / hash / semantic cache | ~$0 | Repeated questions; public answers only |
| L1 | Local classifier (SetFit / DistilmBERT, optional) | ~$0 marginal | Offline / air-gapped, very high volume, latency-critical |
| L2 | `gemini-decision-1` | ~$0.0001 / ticket | Routing, severity, dedupe verification, groundedness check |
| L3 | Embedding + hybrid retrieval + local reranker | ~$0.0001 / ticket | Always; decides whether generation is needed |
| L4 | `claude-haiku-5-5` grounded answer | ~$0.0009 / ticket | Medium-confidence cases |
| L5 | `claude-haiku-5-5` high effort + 12 chunks | ~$0.0014 / ticket | Hard, long, multi-source cases only |
| L6 | Human agent | $3–8 / ticket | Low confidence, policy-sensitive, angry / VIP, user asks for human |

### 4.1 Model matrix (prices as of 2026-12-08, USD / 1M tokens)

| Model | Role | Input | Output | Notes |
|---|---|---:|---:|---|
| `gemini-decision-1` (Google AI Studio) | Route / decide | $0.10 | $0 (0 tokens) | `choice` / `noul` / `score`; 262k context; no caching / batch; free tier |
| `nvidia/nemotron-3.5-embed-8b` (NVIDIA NIM) | Embed | $0 dev tier / self-host | — | 4,096 native dims → request 1,536; `input_type` required; 10,240-token input |
| `claude-haiku-5-5` (Anthropic) | Generate | $0.10 | $0.50 | 1M context, 128k output; cache reads $0.01; ~30% heavier tokenizer than Haiku 4.5 |
| `gemini-4-carbon` | Baseline only | $4.00 | $20.00 | Quality ceiling / naive-cost comparison; never in the hot path |

### 4.2 Nemotron input_type rule

Embedding calls **must** pass `input_type=passage` when indexing and
`input_type=query` when searching. The wrong mode fails silently with worse
recall.

---

## 5. Data model

Multi-tenant from day 1. Every table has `org_id`; Postgres RLS is enforced
with `SET LOCAL app.org_id` inside each transaction. Neon's pooler (PgBouncer,
transaction mode) does not preserve plain `SET` session state — keep
RLS-scoped queries in one transaction, and use the **direct** (non-`-pooler`)
connection string for Alembic migrations, `CREATE INDEX CONCURRENTLY`, and
`pg_dump`.

### 5.1 Tables

| Table | Key columns |
|---|---|
| `organizations` | id, name, slug, plan, model_budget_usd, settings jsonb |
| `users` | id, org_id, email, password_hash, name, locale, role, created_at |
| `teams` | id, org_id, name, description, keywords, active |
| `tickets` | id, org_id, requester_id, subject, body, channel, status, priority, team_id, assignee_id, language, embedding vector(1536), duplicate_of, created_at, resolved_at, resolution_type |
| `ticket_messages` | id, ticket_id, author_id, role, body, is_internal, created_at |
| `attachments` | id, ticket_id, org_id, filename, mime, storage_key, size |
| `kb_documents` | id, org_id, title, source_type, source_url, product, version, locale, status, content_hash, updated_at |
| `kb_chunks` | id, org_id, document_id, chunk_index, content, section_path, embedding vector(1536), tsv, token_count |
| `routing_decisions` | id, ticket_id, model, predicted_team, confidence, probabilities jsonb, latency_ms, cost_usd, created_at |
| `suggestions` | id, ticket_id, org_id, answer, citations jsonb, confidence, groundedness, model, status, edited_answer, accepted_by, created_at |
| `escalations` | id, ticket_id, reason, confidence, assigned_to, sla_due_at, created_at |
| `feedback` | id, ticket_id, suggestion_id, actor_id, action, reason_code, comment, created_at |
| `model_calls` | id, org_id, ticket_id, purpose, provider, model, input_tokens, output_tokens, cached_tokens, cost_usd, latency_ms, created_at |
| `audit_log` | id, org_id, actor_id, action, entity, entity_id, metadata jsonb, created_at |
| `eval_runs` | id, org_id, dataset_version, model_config, metrics jsonb, report_path, created_at |
| `api_keys` | id, org_id, name, key_hash, scopes, last_used_at, revoked_at |

### 5.2 Indexes

- `tickets(org_id, status, created_at)`
- `tickets(org_id, team_id)`
- `kb_chunks` HNSW (`vector_cosine_ops`, `m=16`, `ef_construction=64`) + GIN on `tsv`
- `model_calls(org_id, created_at)`
- `suggestions(ticket_id)`

### 5.3 ER diagram

```mermaid
erDiagram
  ORGANIZATIONS ||--o{ USERS : has
  ORGANIZATIONS ||--o{ TEAMS : has
  ORGANIZATIONS ||--o{ TICKETS : has
  ORGANIZATIONS ||--o{ KB_DOCUMENTS : has
  TICKETS ||--o{ TICKET_MESSAGES : contains
  TICKETS ||--o{ SUGGESTIONS : gets
  TICKETS ||--o{ ROUTING_DECISIONS : gets
  TICKETS ||--o{ ESCALATIONS : may_have
  TICKETS ||--o{ FEEDBACK : receives
  KB_DOCUMENTS ||--o{ KB_CHUNKS : splits_into
  SUGGESTIONS }o--o{ KB_CHUNKS : cites
```

### 5.4 Vector columns

All vector columns are `vector(1536)`; keep `EMBEDDING_DIMENSIONS=1536` aligned
with the Nemotron embedding model (native 4,096 dims, truncated to 1,536).
