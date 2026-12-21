# TriageDesk brain

The working memory of the project: what the system is, the questions asked while building it, what was decided and why, and what is still open. Written 2026-12-21 for engineers and new teammates.

> **No secrets live here.** Redis, database and provider credentials stay in the git-ignored root `.env`. Never paste them into docs, tickets or chat.

**Deeper references:** [`architecture.md`](architecture.md) (model ladder, data model, ER) · [`adr/`](adr/) (decisions 0001–0013) · [`runbooks/key-rotation.md`](runbooks/key-rotation.md) · [`../AGENTS.md`](../AGENTS.md) (commands and gotchas) · [`../PLAN.md`](../PLAN.md) (design intent).

---

## 1. The system in five pictures

Every diagram shows what is **built today**. Dashed boxes are planned, not built. Each picture links to its self-contained HTML source.

### 1.1 System overview
How the browser, API, worker, database, Redis and model providers fit together.

[![System overview](diagrams/01-system-overview.png)](diagrams/01-system-overview.html)

### 1.2 What every model-calling request passes
The gates in order: body-size cap → auth → rate limit → budget → capability check → handler.

[![Request guardrails](diagrams/02-request-guardrails.png)](diagrams/02-request-guardrails.html)

### 1.3 One ticket, from creation to an agent's reply
Create → queue (or in-process) → route → draft → agent claims, accepts or rejects.

[![Ticket lifecycle](diagrams/03-ticket-lifecycle.png)](diagrams/03-ticket-lifecycle.html)

### 1.4 How a draft answer is made, and when it is refused
Injection strip → PII redaction → retrieval → generation → citation check → groundedness gate.

[![AI answer pipeline](diagrams/04-ai-answer-pipeline.png)](diagrams/04-ai-answer-pipeline.html)

### 1.5 Where each piece runs
App host, Neon, Upstash, model providers.

[![Deployment](diagrams/05-deployment.png)](diagrams/05-deployment.html)

---

## 2. Questions and answers

Grouped by topic. Questions are the ones asked, with typos cleaned up. Answers are condensed.

### 2.1 The starting audit

**Q. Agents pick up each ticket and work on it alone. Do we need a background queue? Is there rate limiting on the endpoints? Are input and output validation, prompt-injection defence and guardrails in place?**

State at the time of the audit:

| Area | Finding |
|---|---|
| Background work | Auto-triage ran in the API process with `asyncio.create_task`. A restart lost the run, nothing retried it, and nothing capped how many ran at once. Ticket creation never failed because of it. |
| Rate limiting | **None.** The only limit was a per-agent daily cap on suggestions. Login had no throttle. |
| Budget | The code to compute spend existed but was only used for the admin display. Nothing stopped model calls when the budget ran out. |
| Claiming a ticket | `PATCH assignee_id` was a plain update, so two agents could overwrite each other. |
| Input validation | Good: Pydantic length limits (ticket and message 20,000 chars, KB paste 5 MB), upload cap, SSRF guard on URL ingestion. Gap: no server-level body-size limit. |
| Prompt injection | Applied to **routing text only**. The draft-generation path and knowledge-base chunks were not cleaned. Detection was regex-only. |
| Output guardrails | Citation validation, groundedness gate (0.85), human accept step, confidence bands. No output moderation. |
| PII | Redacted before model calls for routing, retrieval, generation and duplicate detection. |

All the gaps above have since been closed, except where §5 says otherwise.

### 2.2 Background queue

**Q. Can we use Celery? Use Redis Cloud.**
Celery works with Redis, but it is built for synchronous code. Our API, database layer and provider calls are all async, so every task would need `asyncio.run(...)` and its own database engine per worker process. It also polls Redis constantly, which costs more on a per-command service like Upstash. **Arq** is async-native and runs our existing async functions directly.

**Q. So we use only the Arq worker, right?**
Yes. Arq only, no Celery. Built and checked live against Upstash.

**Q. Redis: use the Upstash instance.**
Done. `REDIS_URL` in the git-ignored `.env` now points at Upstash over TLS (`rediss://`). A ping and a counter round-trip passed.

How the queue behaves:

- The API queues one job per ticket (`triage:<ticket id>`), but **only while a worker heartbeat is visible in Redis**. Otherwise it triages in its own process, as before. A forgotten worker therefore never leaves tickets stuck.
- `WORKER_MAX_JOBS` (default 5) caps concurrent model calls. A job that was running when the worker restarted is re-run (up to 3 tries).
- Arq 0.28 requires `redis<6`, so the Redis client went from 8.2 to 5.3. Nothing in the app needed the newer client.
- The job still never raises, so provider errors are not retried; the ticket is left for an agent.

### 2.3 Rate limiting

**Q. Do proper rate limiting on the endpoints, using Redis.**
Fixed-window counters in Redis (`app/core/rate_limit.py`; HTTP side in `app/api/limits.py`):

| Bucket | Default | Keyed by |
|---|---|---|
| Login | 20 / min | client IP |
| Login | 10 / 15 min | e-mail (hashed) |
| Register | 10 / hour | client IP |
| Ticket create | 20 / min | user |
| Model calls (route, preview, suggestions, related, KB search) | 30 / min | user |
| KB ingest and reindex | 10 / min | user |

A blocked request gets `429` with `Retry-After` and `RateLimit-*` headers. If Redis is unreachable the limiter **fails open** (allows and logs): locking everyone out because a cache is down is the worse failure. `X-Forwarded-For` is ignored unless `TRUSTED_PROXY_HOPS` is greater than 0, because a client can forge it. All numbers are env-tunable.

### 2.4 Request body size

**Q. There is no server-level body-size limit. Fix it the standard, best way.**
`MaxBodySizeMiddleware` (`app/core/body_limit.py`) is a pure ASGI middleware: 1 MiB everywhere, 25 MiB on `/api/v1/kb/*` (uploads and pasted documents). A declared `Content-Length` over the limit gets `413` without reading anything; a chunked body with no length is counted as it streams and cut off. It sits inside CORS so the 413 still carries CORS headers.

### 2.5 Prompt injection

**Q. Detection is regex-only, so paraphrases and non-English text get through. Fix it the standard, best way.**
Pattern matching can only be narrowed, not made complete, so the fix is layers:

1. **Normalise before matching:** NFKC folds full-width letters and ligatures, zero-width and bidi characters are removed, and Cyrillic/Greek look-alikes are matched as Latin (matching only; real Russian or Greek text is never rewritten).
2. **More patterns:** prompt extraction, jailbreak personas, forged `<context>`/`<ticket>` boundaries, and "ignore the previous instructions" in Spanish, French, German, Portuguese, Chinese, Japanese and Hindi.
3. **Clean every untrusted input to generation:** the ticket query and **every knowledge chunk** (a poisoned document is an indirect injection). The groundedness check also sees only the cleaned chunks.
4. **Delimit and instruct:** both generation prompts wrap ticket and context in tags and tell the model they are untrusted data.
5. **Still the real defence:** citation validation, the groundedness gate, and the agent's accept step.

Still true: paraphrases and most languages get through. An LLM-based classifier was **not** added (cost and latency); it is the next step if needed.

### 2.6 Budget

**Q. Enforce the budget before model calls.**
Every model-calling route now carries a budget gate. In `block` mode, once month-to-date spend reaches the org budget, it returns `402`. Auto-triage skips the ticket instead of calling models. Escalation is deliberately **not** gated: it must still work with its template summary.
Default mode is `warn`, and **nothing in the UI or API sets `block` yet** (see §5).

### 2.7 Ticket claiming

**Q. Make claiming atomic: `UPDATE … WHERE assignee_id IS NULL`.**
New `POST /tickets/{id}/claim` is one conditional UPDATE: concurrent claims have exactly one winner and the loser gets `409`. Claiming your own ticket again is a no-op. The "Assign to me" button now uses it and shows only on unassigned tickets. `PATCH assignee_id` stays as an explicit reassignment and **can still overwrite**.

### 2.8 These docs

**Q. Put all of this in `docs/brain.md` with clear architecture diagrams for the whole system.**
Settled in a short interview:

- Diagram style: the dark variant, paper `#2d3142`, ink `#f5f5f5`, muted `#bfc0c0`, accent `#f08a59`; Instrument Serif, Geist, Geist Mono.
- Existing `architecture.md` and `diagrams/triage-architecture.html` are left untouched and linked.
- Five diagrams, as built, with not-built items dashed; HTML source plus PNG embedded here.
- Curated, grouped, no secrets, written for engineers and new teammates.

---

## 3. Decisions

| Decision | Why | Where |
|---|---|---|
| Arq, not Celery | Async-native; lighter on Redis | `app/worker.py`, `app/core/queue.py` |
| Queue only when a worker heartbeat exists, else run in-process | A missing worker must never stall tickets | `auto_triage.dispatch` |
| Rate limiter fails open | Availability beats throttling during a Redis outage | `app/core/rate_limit.py` |
| Counter = INCR + EXPIRE NX in one transaction | A crash can never leave a counter without a TTL | `app/core/redis.py` |
| Budget enforced at entry points, not inside services | One check per request, services stay pure | `enforce_budget`, `run_in_background` |
| Escalation not budget-gated | It has a deterministic fallback | `tickets.py` |
| Claim is a separate endpoint | Reassignment stays explicit; claim never overwrites | `POST /tickets/{id}/claim` |
| Injection cleaning runs on chunks too | Indirect injection through the knowledge base | `answering._strip_injections` |
| Look-alike folding is match-only | Real Russian/Greek text must stay readable | `injection.py` |
| Upstash as Redis | Chosen by the owner | `.env` (git-ignored) |

---

## 4. How to run it

From `backend/` with the venv (Windows PowerShell):

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000     # API
.\.venv\Scripts\python.exe -m arq app.worker.WorkerSettings                # worker (set PYTHONUTF8=1 to silence a log-encoding error)
.\.venv\Scripts\python.exe -m pytest -q                                    # offline tests
.\.venv\Scripts\python.exe scripts\run_db_tests.py tests\test_claim_db.py -q   # opt-in DB tests
.\.venv\Scripts\python.exe -m ruff check app
```

The worker needs the same `.env` as the API, including `CREDENTIALS_ENCRYPTION_KEY`; a dev-only ephemeral key cannot decrypt provider keys the API stored. New settings are listed in `.env.example` (`TRIAGE_QUEUE_ENABLED`, `WORKER_MAX_JOBS`, `RATE_LIMIT_*`, `MAX_*_BODY_BYTES`, `TRUSTED_PROXY_HOPS`).

---

## 5. Known gaps and next steps

| Gap | Detail |
|---|---|
| Budget `block` mode has no switch | Enforcement works, but nothing in the UI or API sets `block`; it is a database setting today. |
| `PATCH assignee_id` can overwrite | Kept for deliberate reassignment. |
| Injection detection is pattern-based | An LLM classifier is the next layer if the risk justifies the cost. |
| Provider errors are not retried | Triage never raises, so Arq cannot retry on a provider failure; the ticket is left for an agent. |
| No output moderation | Toxicity or leaked PII in generated text is not checked. |
| Weekly feedback report | Feedback rows are captured; nothing aggregates them. |
| Docker Compose | Not built. |
| `test_kb_db.py`: 8 failing DB tests | The route returns `201` for `POST /kb/documents`; the tests expect `200`. Present in the committed code before the work above. Not fixed. |

## 6. Verification status (2026-12-21)

- Offline suite: **585 passed, 107 DB-gated skipped**; `ruff check app` clean; `npm run typecheck` clean.
- DB suites run against Postgres: claim, auto-triage, API and suggestion tests pass.
- Arq checked live on Upstash: a worker picked up and finished an enqueued job.
- **Not verified:** the frontend in a browser, rate limiting end to end through a live API, and the diagrams' accuracy against a running deployment.
