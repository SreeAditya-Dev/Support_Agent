# Benchmarks — TriageDesk

Benchmark results, cost model, and the experiment matrix. Per **PLAN.md §11.4**,
eval reports are stored in `backend/evals/reports/` and the latest is published
here.

---

## 1. Latest eval report

> **No eval report has been generated yet.** Run the eval harness to produce the
> first baseline report, then copy the summary here.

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

### 1.2 CI gates (PLAN §11.4)

| Gate | Threshold | Action on failure |
|---|---|---|
| Faithfulness / hallucination rate | ≤ 2% | Fail CI |
| Routing macro-F1 | ≤ 3 points below baseline | Fail CI |
| Cross-tenant leak test | must pass | Block merge |
| Cost per ticket increase | ≤ 20% vs baseline | Warn (fail on release branch) |

### 1.3 Template (fill in after first run)

| Metric | Value | Target |
|---|---|---|
| Total tickets evaluated | — | 300–500 |
| Routing accuracy | — | — |
| Routing macro-F1 | — | — |
| Low-confidence rate | — | — |
| Routing p50 latency | — | — |
| Routing p95 latency | — | < 500 ms |
| Cost per 1k tickets (routing) | — | — |
| Retrieval recall@6 | — | — |
| Retrieval MRR | — | — |
| Retrieval nDCG@6 | — | — |
| Retrieval p95 latency | — | < 200 ms |
| Answer hallucination rate | — | ≤ 2% |
| Answer refusal rate | — | — |
| Answer citation precision | — | — |
| Answer avg groundedness | — | — |
| Answer p95 latency | — | < 5 s |
| Deflection rate | — | — |
| Containment rate | — | — |
| Cost per ticket (total) | — | ~$0.00063 |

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
| Routing | keyword → Decision 1 → SetFit → DistilmBERT | What accuracy do we gain per $ and ms? | Pending |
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
| Routing p95 | < 500 ms | — |
| Retrieval p95 | < 200 ms | — |
| First AI draft p95 | < 5 s | — |

The k6 load test (`infra/k6/load_test.js`) validates the routing p95 (< 500 ms)
and retrieval p95 (< 200 ms) targets at 50 RPS on `GET /api/v1/tickets` and
`POST /api/v1/kb/search`.
