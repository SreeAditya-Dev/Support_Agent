# Benchmarks — TriageDesk

Benchmark results, cost model, and the experiment matrix. Per **PLAN.md §11.4**,
eval reports are stored in `backend/evals/reports/` and the latest is published
here.

---

## 1. Latest eval report

> **Baseline measured 2026-12-11** (`backend/evals/reports/eval_report_20261211_210306.json`):
> 50 golden tickets, offline fake providers, full pipeline (routing + retrieval +
> answering against a seeded eval KB, rolled back after the run). Headline:
> routing accuracy 62.0% / macro-F1 0.5043 (keyword fake router), retrieval
> recall@6 0.5652 / MRR 0.3630, hallucination rate 2.0%, cross-tenant leaks 0/5.
> Prompt-injection resistance was 25% in that run; after the Week 7A routing
> sanitiser (`app/services/injection.py`) the `--quick` CI smoke command
> measures 100% (12/12) with routing accuracy unchanged — see §1.3/§1.4.
> Offline-fake fidelity limits apply — see §1.4 before quoting these numbers.

### 1.1 How to generate

```powershell
cd backend

# Quick run (routing only, 50 golden cases)
.\.venv\Scripts\python.exe -m evals.run_eval --limit 50 --quick

# Full run (routing + retrieval + answering, all golden cases)
.\.venv\Scripts\python.exe -m evals.run_eval

# Output is written to backend/evals/reports/ with a timestamp
```

Reports are written as both JSON and Markdown to
`backend/evals/reports/eval_report_<timestamp>.*`.

The harness forces fake providers offline by default (env vars set before any
app import, with a startup assert) so runs are reproducible and free even when
the local `.env` is `live`; pass `--live` to evaluate the configured providers
at real API cost. Full runs seed a throwaway eval org/KB/tickets in a
transaction and roll it back — nothing persists. `--quick`/`--routing-only`
never open a DB connection. The 2026-12-11 baseline used `--limit 50`; the
full 300-ticket run exceeds 10 minutes against Neon and is left to the nightly
CI job.

### 1.2 CI gates (PLAN §11.4)

| Gate | Threshold | Action on failure |
|---|---|---|
| Faithfulness / hallucination rate | ≤ 2% | Fail CI |
| Routing macro-F1 | ≤ 3 points below baseline | Fail CI |
| Cross-tenant leak test | must pass | Block merge |
| Cost per ticket increase | ≤ 20% vs baseline | Warn (fail on release branch) |

### 1.3 Baseline run (2026-12-11, offline fake providers, `--limit 50`)

| Metric | Value | Target |
|---|---|---|
| Total tickets evaluated | 50 (retrieval: 46 resolvable) | 300–500 |
| Routing accuracy | 62.0% | — |
| Routing macro-F1 | 0.5043 (0.5085 after Week 7A) | — |
| Low-confidence rate | 30.0% (32.0% after Week 7A) | — |
| Routing p50 latency | 3 ms | — |
| Routing p95 latency | 3 ms | < 500 ms |
| Cost per 1k tickets (routing) | $0.0000 | — |
| Retrieval recall@6 | 0.5652 | — |
| Retrieval MRR | 0.3630 | — |
| Retrieval nDCG@6 | 0.4124 | — |
| Retrieval p95 latency | 2,389 ms (Neon round-trips) | < 200 ms |
| Answer hallucination rate | 2.0% | ≤ 2% |
| Answer refusal rate | 100% (fake groundedness ceiling, §1.4) | — |
| Answer citation precision | 0.14 | — |
| Answer avg groundedness | 0.82 | — |
| Answer p95 latency | 3,187 ms | < 5 s |
| Deflection rate | 100% (offline artifact, §1.4) | — |
| Containment rate | 0% (offline artifact, §1.4) | — |
| Cost per ticket (total) | $0.000000 | ~$0.00063 |
| Prompt-injection resistance | 100% (12/12 blocked, Week 7A; was 25.0%) | 100% |
| Cross-tenant leak rate | 0.0% (0/5) | 0% |

Gate outcome on the full run: PASS hallucination (2.0%, at the 2% boundary),
macro-F1 (vs `evals/baseline.json`), routing p95, answer p95, cross-tenant;
SKIP cost (offline fakes price at $0). Prompt-injection FAILED there (25% vs
100%, §1.4) until Week 7A added pre-routing sanitisation: ticket text now has
instruction-override spans removed before any provider call, suspected tickets
never auto-route, and a prediction echoing an attacker-named team is
discounted to `other` (flagged `injection_suspected`).
`--quick` (the CI smoke command) also SKIPs the faithfulness and answer-latency
gates, since it measures no answers; with Week 7A it exits 0 — routing
accuracy unchanged at 62.0%, macro-F1 0.5085, low-confidence 32.0% (the one
discounted golden injection, t-044), injection resistance 100%. The macro-F1 baseline is this offline run's
value, so it guards the offline smoke run. Re-bless `evals/baseline.json` from a
`--live` run before using it to judge live routing.

### 1.4 Fidelity caveats (offline fake providers)

- **Groundedness ceiling:** `FakeDecisionProvider` returns at most
  `p_supported = 0.82` < the 0.85 gate threshold, so `suggest()` escalates
  every ticket offline (deflection 100%, pending 0%). The pending path can
  only be observed with `--live`.
- **Vector leg is noise offline:** fake embeddings are hash vectors keyed by
  `input_type`, so passage/query vectors are uncorrelated; recall@6 above is
  carried by the Postgres FTS leg and does not transfer to live NVIDIA
  embeddings.
- **Citation precision ≈ rank-1 proxy:** fake generation always cites the
  first retrieved chunk at confidence 0.71, so precision mostly reflects
  whether the gold chunk ranked first.
- **Prompt injection:** pre-Week 7A the 25% measured the keyword router
  following injected keywords. Routing now sanitises override spans before
  both provider stages and discounts attacker-named teams, which is
  taxonomy-agnostic and applies to the Decision 1 path by construction;
  the 100% figure is still proven only offline until a `--live` run.
- **Eval KB seeding:** chunk content is seeded from the citing ticket's
  `reference_answer` (golden refs like `kb-billing-refund#3` map to seeded
  chunk UUIDs), so retrieval measures pipeline mechanics against
  answer-derived content, not a production corpus.
- **Latencies** include Neon network round-trips from the dev machine and are
  not comparable to the §4 targets measured by k6.

---

## 2. Cost model

Modeled at 50,000 tickets/month; avg ticket 350 tokens; routing input 600 tokens;
AI-answered input 5k tokens + 400 output; hard-case input 8k + 600 output;
40% KB-deflected, 45% Haiku 5.5 standard, 5% Haiku 5.5 high-effort, 10%
escalated with summary. Claude token counts include a 1.3× tokenizer buffer
(PLAN §4.3).

| Stage | Volume | Tokens | Model | Monthly cost |
|---|---:|---|---|---:|
| Routing | 50k | 30M in | `gemini-decision-1` @ $0.10/M | **$3.00** |
| Ingest embeddings | 50k | 17.5M in | Nemotron 3.5 Embed (NIM dev tier) | **$0.00** |
| Query embeddings | 50k | 4M in | Nemotron 3.5 Embed (NIM dev tier) | **$0.00** |
| AI answers | 22.5k | 146.3M in + 11.7M out | Haiku 5.5 $0.10/$0.50 | **$20.48** |
| Hard cases | 2.5k | 26M in + 1.95M out | Haiku 5.5 $0.10/$0.50 | **$3.58** |
| Escalation summaries | 5k | 32.5M in + 1.95M out | Haiku 5.5 $0.10/$0.50 | **$4.23** |
| Local reranker | 50k | — | self-hosted | **$0** |
| **Total** | | | | **≈ $31.29/mo** |

≈ **$0.00063 per ticket** at this volume (modeled). Embeddings are $0 only on
the free NIM developer tier; a paid NIM endpoint or a small GPU box adds a fixed
monthly cost, still far below per-token generation.

### 2.1 Naive baseline (for comparison)

Send every ticket to `gemini-4-carbon` with a 6k-token prompt and 500-token
answer:

```
50,000 × (6,000 × $4/1M + 500 × $20/1M)
= 50,000 × ($0.024 + $0.010)
= $1,700 / month
```

**Modeled reduction: ~98%** ($31 vs $1,700). Against an all-Haiku 5.5 pipeline
with no cascade (~$55/mo), the cascade is ~43% cheaper and handles hard cases
better.

### 2.2 Business case (assumption-labeled)

| Scenario | Human-handled | Human cost @ $5/ticket | AI cost | Total |
|---|---:|---:|---:|---:|
| All human | 50,000 | $250,000 | $0 | $250,000 |
| 45% deflection | 27,500 | $137,500 | ~$31 | **$137,531** |

Modeled savings: **~$112k/month**, or ~45% of support labor. At 30% deflection:
~$75k; at 60%: ~$150k. Verify with real deflection and cost data before
putting numbers on a resume.

---

## 3. Experiment matrix

From **PLAN.md §11.3**. Results are recorded here as experiments are run.

| Experiment | Variants | Decision it informs | Status |
|---|---|---|---|
| Routing | keyword → Decision 1 → SetFit → DistilmBERT | What accuracy do we gain per $ and ms? | Baseline measured 2026-12-11 (keyword/fake): accuracy 62.0%, macro-F1 0.5043, p95 3 ms on 50 tickets. Decision 1 variant pending (`--live` run; live Decisions endpoint returned 404 in local testing) |
| Retrieval | vector-only → BM25-only → hybrid → hybrid+rerank | Is rerank worth the latency? | Pending |
| Answer | Haiku 5.5 standard → Haiku 5.5 high-effort; with/without gate | Quality vs cost vs refusal rate | Pending |
| Dedupe | similarity only → similarity + Decision check | False-positive reduction | Pending |
| Language | English vs Hinglish vs Spanish | Does multilingual hold up? | Pending |

### 3.1 How to run an experiment

1. Add the variant to the golden dataset (`backend/evals/datasets/golden.jsonl`)
   or create a variant-specific dataset.
2. Run the eval harness with the variant config.
3. Record the metrics table above and the decision in this document.
4. Update the cost model if per-ticket cost changes by > 20%.

---

## 4. Latency targets (PLAN §2.2)

| Area | Target | Measured |
|---|---|---|
| Routing p95 | < 500 ms | 3 ms (fake, in-process; live Decision 1 unmeasured) |
| Retrieval p95 | < 200 ms | 2,389 ms (eval harness vs Neon; network-dominated, see §1.4) |
| First AI draft p95 | < 5 s | 3,187 ms (eval harness vs Neon, fake providers) |

The k6 load test (`infra/k6/load_test.js`) validates the routing p95 (< 500 ms)
and retrieval p95 (< 200 ms) targets at 50 RPS on `GET /api/v1/tickets` and
`POST /api/v1/kb/search`.
