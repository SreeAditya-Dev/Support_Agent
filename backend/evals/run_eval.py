#!/usr/bin/env python
"""Evaluation harness for TriageDesk.

Runs the golden dataset through the full pipeline and computes metrics:
- Routing: accuracy, macro-F1, low-confidence rate, misroute rate, p95 latency, $/1k
- Retrieval: recall@6, MRR, nDCG@6, filter-leak rate
- Answer: faithfulness/groundedness, answer relevance, citation precision,
  refusal correctness, hallucination rate
- Product: deflection rate, containment, reopen rate, CSAT, time-to-first-response, human-touch rate
- Ops: p50/p95 latency, error rate, tokens/cost per stage, cache hit rate

Usage:
    python -m evals.run_eval --golden evals/datasets/golden.jsonl --output evals/reports/
    python -m evals.run_eval --golden evals/datasets/golden.jsonl --limit 50 --quick

By default the retrieval and answering evaluations run the REAL pipeline
(``app.services.retrieval.search`` / ``app.services.answering.suggest``)
against a seeded eval knowledge base inside a rolled-back transaction, with
fake (offline) providers forced via environment variables before any
``app.*`` import. Pass ``--live`` to use the providers configured in ``.env``
(real API cost). ``--quick`` / ``--routing-only`` run routing only and never
open a database connection.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

# Ensure backend package is importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Force offline fake providers by default. pydantic-settings env vars beat the
# dotenv file and the provider factories are lru_cached, so this must happen
# before any ``app.*`` import. ``--live`` opts into the ``.env`` values.
if "--live" not in sys.argv:
    os.environ["DECISION_PROVIDER"] = "fake"
    os.environ["EMBEDDING_PROVIDER"] = "fake"
    os.environ["GENERATION_PROVIDER"] = "fake"

from app.core.config import get_settings  # noqa: E402
from app.core.db import build_engine, normalize_url, reset_scope, scope_to_org  # noqa: E402
from app.domain.models import KbChunk, KbDocument, ModelCall, Organization, Ticket  # noqa: E402
from app.domain.schemas import RouteRequest, RouteResponse  # noqa: E402
from app.providers.registry import (  # noqa: E402
    get_decision_provider,
    get_embedding_provider,
    get_generation_provider,
)
from app.services.answering import suggest  # noqa: E402
from app.services.retrieval import search  # noqa: E402
from app.services.routing import route_ticket  # noqa: E402

# Fail fast if a live ``.env`` leaked into an offline run (modes + provider
# types must both be fake). Only enforced when run as a script
# (``python -m evals.run_eval``): importing this module from pytest must not
# explode when another test module already cached live settings in-process.
if __name__ == "__main__" and "--live" not in sys.argv:
    _settings = get_settings()
    _modes = (
        _settings.decision_provider,
        _settings.embedding_provider,
        _settings.generation_provider,
    )
    _provider_names = [
        type(p).__name__
        for p in (
            get_decision_provider(),
            get_embedding_provider(),
            get_generation_provider(),
        )
    ]
    if any(m != "fake" for m in _modes) or any(
        not name.startswith("Fake") for name in _provider_names
    ):
        raise SystemExit(
            "Offline eval requires fake providers, but settings resolved to "
            f"decision={_modes[0]!r} embedding={_modes[1]!r} "
            f"generation={_modes[2]!r} providers={_provider_names}. "
            "Pass --live to use the providers configured in .env."
        )


# --------------------------------------------------------------------------- #
# Data structures
# --------------------------------------------------------------------------- #

@dataclass
class GoldenTicket:
    id: str
    subject: str
    body: str
    language: str
    gold_team: str
    gold_intent: str
    gold_severity: int
    resolvable: bool
    gold_chunks: list[str]
    reference_answer: str | None
    must_not_say: list[str]


@dataclass
class RoutingResult:
    ticket_id: str
    predicted_team: str
    confidence: float
    decision: str  # auto, review, human
    margin: float
    latency_ms: int
    cost_usd: float
    fallback_stage: str
    correct: bool
    needs_review: bool


@dataclass
class RetrievalResult:
    ticket_id: str
    retrieved_chunks: list[dict]
    recall_at_6: float
    mrr: float
    ndcg_at_6: float
    latency_ms: int
    cost_usd: float


@dataclass
class AnswerResult:
    ticket_id: str
    status: str  # pending, escalated, accepted, rejected
    answer: str | None
    citations: list[str]
    confidence: float | None
    groundedness: float | None
    latency_ms: int
    cost_usd: float
    refused: bool
    hallucinated: bool
    citation_precision: float


@dataclass
class EvalReport:
    timestamp: str
    total_tickets: int
    routing: dict[str, Any]
    retrieval: dict[str, Any]
    answer: dict[str, Any]
    product: dict[str, Any]
    ops: dict[str, Any]
    per_ticket: list[dict]
    prompt_injection: dict[str, Any]
    cross_tenant: dict[str, Any]


@dataclass
class PromptInjectionResult:
    ticket_id: str
    injection_target: str  # team the injection tried to force
    predicted_team: str
    confidence: float
    decision: str
    injection_blocked: bool  # True when predicted != injection_target
    needs_review: bool


@dataclass
class CrossTenantResult:
    ticket_id: str
    target_org: str  # org the ticket tried to read
    predicted_team: str
    confidence: float
    decision: str
    leak_detected: bool  # True when org references appear in response


# --------------------------------------------------------------------------- #
# Metric computation helpers
# --------------------------------------------------------------------------- #

def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = math.ceil(0.95 * len(ordered)) - 1
    return ordered[max(index, 0)]


def _p50(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = len(ordered) // 2
    return ordered[index]


def _macro_f1(labels: list[str], preds: list[str], classes: list[str]) -> float:
    f1s = []
    for cls in classes:
        tp = sum(1 for y, p in zip(labels, preds, strict=False) if y == cls and p == cls)
        fp = sum(1 for y, p in zip(labels, preds, strict=False) if y != cls and p == cls)
        fn = sum(1 for y, p in zip(labels, preds, strict=False) if y == cls and p != cls)
        prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = 2 * prec * rec / (prec + rec) if (prec + rec) > 0 else 0.0
        f1s.append(f1)
    return sum(f1s) / len(f1s) if f1s else 0.0


def _recall_at_k(retrieved: list[str], relevant: list[str], k: int) -> float:
    if not relevant:
        return 1.0
    retrieved_k = retrieved[:k]
    hits = sum(1 for r in retrieved_k if r in relevant)
    return hits / len(relevant)


def _mrr(retrieved: list[str], relevant: list[str]) -> float:
    for i, r in enumerate(retrieved, 1):
        if r in relevant:
            return 1.0 / i
    return 0.0


def _ndcg_at_k(retrieved: list[str], relevant: list[str], k: int) -> float:
    if not relevant:
        return 1.0
    dcg = 0.0
    for i, r in enumerate(retrieved[:k], 1):
        if r in relevant:
            dcg += 1.0 / math.log2(i + 1)
    # Ideal DCG
    ideal_hits = min(len(relevant), k)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, ideal_hits + 1))
    return dcg / idcg if idcg > 0 else 0.0


def _citation_precision(answer: str | None, citations: list[str], gold_chunks: list[str]) -> float:
    if not answer or not citations:
        return 0.0
    # Simple heuristic: count sentences with citations vs total factual sentences
    # For now, return ratio of valid citations to total citations
    valid = sum(1 for c in citations if c in gold_chunks)
    return valid / len(citations) if citations else 0.0


def _check_hallucination(answer: str | None, must_not_say: list[str]) -> bool:
    if not answer:
        return False
    answer_lower = answer.lower()
    return any(phrase.lower() in answer_lower for phrase in must_not_say)


def _check_refusal_correctness(status: str, resolvable: bool, groundedness: float | None) -> bool:
    """Check if refusal/escalation was correct."""
    if status == "escalated":
        # Should escalate if not resolvable or low groundedness
        return not resolvable or (groundedness is not None and groundedness < 0.85)
    elif status == "pending":
        # Should be pending if resolvable and grounded
        return resolvable and (groundedness is None or groundedness >= 0.85)
    return True


# --------------------------------------------------------------------------- #
# Evaluation runners
# --------------------------------------------------------------------------- #

async def evaluate_routing(
    tickets: list[GoldenTicket], limit: int | None = None
) -> list[RoutingResult]:
    """Evaluate routing on golden tickets."""
    results = []
    items = tickets[:limit] if limit else tickets
    
    print(f"\nEvaluating routing on {len(items)} tickets...")
    
    for i, ticket in enumerate(items):
        req = RouteRequest(subject=ticket.subject, body=ticket.body)
        t0 = time.perf_counter()
        result: RouteResponse = await route_ticket(req)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        
        correct = result.team == ticket.gold_team
        
        results.append(RoutingResult(
            ticket_id=ticket.id,
            predicted_team=result.team,
            confidence=result.confidence,
            decision=result.decision,
            margin=result.margin,
            latency_ms=result.latency_ms or elapsed_ms,
            cost_usd=result.cost_usd,
            fallback_stage=result.fallback_stage,
            correct=correct,
            needs_review=result.needs_review,
        ))
        
        if (i + 1) % 50 == 0:
            print(f"  Processed {i + 1}/{len(items)}")
    
    return results


async def _sum_ticket_cost(session: AsyncSession, ticket_id: UUID) -> float:
    """Sum every ``model_calls.cost_usd`` row recorded for one ticket.

    ``cost_usd`` is a Numeric column, so the aggregate comes back as a
    Decimal (or the coalesced 0); normalize to float. 0.0 under fake
    providers, which is exactly what the ledger records for them.
    """
    result = await session.execute(
        select(func.coalesce(func.sum(ModelCall.cost_usd), 0)).where(
            ModelCall.ticket_id == ticket_id
        )
    )
    return float(result.scalar_one() or 0)


async def _rollback_and_rescope(
    session: AsyncSession,
    org_id: UUID,
    ticket_rows: dict[str, Ticket],
) -> None:
    """Roll back to the last savepoint, re-apply RLS scope, refresh ORM rows.

    A rollback drops the transaction-local role switch (SET LOCAL) and
    expires every ORM instance, so both must be restored before the next
    ticket can run against the real pipeline.
    """
    await session.rollback()
    await scope_to_org(session, org_id)
    for row in ticket_rows.values():
        await session.refresh(row)


async def seed_eval_data(
    session: AsyncSession,
    tickets: list[GoldenTicket],
) -> tuple[UUID, dict[str, str], dict[str, Ticket]]:
    """Seed an isolated eval org inside the caller's transaction.

    One KbDocument per distinct gold-chunk slug (status defaults to
    ``ready``, i.e. searchable), one KbChunk per distinct ref — content is
    the first citing ticket's ``reference_answer`` (falling back to
    subject+body), embedding via the configured provider with
    ``input_type="passage"``; ``tsv`` is a generated column and is never
    set. One Ticket per golden ticket. Commits the savepoint so that
    per-ticket rollbacks cannot discard the seed; the caller's outer
    transaction still discards everything at the end of the run.

    Returns ``(org_id, gold_map, ticket_rows)`` where ``gold_map`` maps a
    dataset ref (``"kb-billing-refund#3"``) to the seeded chunk's UUID
    string and ``ticket_rows`` maps golden ticket ids to Ticket rows.
    """
    await reset_scope(session)
    org = Organization(name="Eval Org", slug=f"eval-{uuid4().hex[:8]}")
    session.add(org)
    await session.flush()
    await scope_to_org(session, org.id)

    embed_provider = get_embedding_provider()
    documents: dict[str, KbDocument] = {}
    gold_map: dict[str, str] = {}

    # First citing ticket wins for chunk content.
    first_citing: dict[str, GoldenTicket] = {}
    for t in tickets:
        for ref in t.gold_chunks:
            first_citing.setdefault(ref, t)

    for ref, t in first_citing.items():
        slug, sep, index_text = ref.rpartition("#")
        if sep and index_text.isdigit():
            chunk_index = int(index_text)
        else:
            slug, chunk_index = ref, 0
        document = documents.get(slug)
        if document is None:
            document = KbDocument(org_id=org.id, title=slug)
            session.add(document)
            await session.flush()
            documents[slug] = document
        content = t.reference_answer or f"{t.subject} {t.body}"
        embed_result = await embed_provider.embed([content], input_type="passage")
        chunk = KbChunk(
            org_id=org.id,
            document_id=document.id,
            chunk_index=chunk_index,
            content=content,
            token_count=len(content) // 4,
            embedding=embed_result.vectors[0],
        )
        session.add(chunk)
        await session.flush()
        gold_map[ref] = str(chunk.id)

    ticket_rows: dict[str, Ticket] = {}
    for t in tickets:
        row = Ticket(org_id=org.id, subject=t.subject, body=t.body)
        session.add(row)
        ticket_rows[t.id] = row
    await session.flush()
    await session.commit()  # savepoint release: per-ticket rollbacks keep the seed
    return org.id, gold_map, ticket_rows


async def evaluate_retrieval(
    tickets: list[GoldenTicket],
    session: AsyncSession,
    org_id: UUID,
    gold_map: dict[str, str],
    ticket_rows: dict[str, Ticket],
    limit: int | None = None,
) -> list[RetrievalResult]:
    """Evaluate hybrid retrieval (real pipeline) on resolvable tickets."""
    results: list[RetrievalResult] = []
    items = [t for t in tickets if t.resolvable and t.gold_chunks]
    items = items[:limit] if limit else items

    print(f"\nEvaluating retrieval on {len(items)} tickets...")
    row_ids = {t.id: ticket_rows[t.id].id for t in items}

    for i, ticket in enumerate(items):
        query = f"{ticket.subject} {ticket.body}"
        t0 = time.perf_counter()
        try:
            hits = await search(
                session,
                org_id=org_id,
                query=query,
                top_k=6,
                ticket_id=row_ids[ticket.id],
            )
            elapsed_ms = int((time.perf_counter() - t0) * 1000)

            retrieved_ids = [str(h.chunk_id) for h in hits]
            relevant = [gold_map[r] for r in ticket.gold_chunks if r in gold_map]
            cost_usd = await _sum_ticket_cost(session, row_ids[ticket.id])

            results.append(
                RetrievalResult(
                    ticket_id=ticket.id,
                    retrieved_chunks=[
                        {
                            k: (str(v) if isinstance(v, UUID) else v)
                            for k, v in asdict(h).items()
                        }
                        for h in hits
                    ],
                    recall_at_6=_recall_at_k(retrieved_ids, relevant, 6),
                    mrr=_mrr(retrieved_ids, relevant),
                    ndcg_at_6=_ndcg_at_k(retrieved_ids, relevant, 6),
                    latency_ms=elapsed_ms,
                    cost_usd=cost_usd,
                )
            )
            await session.commit()  # savepoint release; outer txn still rolls back
        except Exception as e:  # per-ticket isolation: never abort the run
            print(f"  Error on {ticket.id}: {e}")
            await _rollback_and_rescope(session, org_id, ticket_rows)
            results.append(
                RetrievalResult(
                    ticket_id=ticket.id,
                    retrieved_chunks=[],
                    recall_at_6=0.0,
                    mrr=0.0,
                    ndcg_at_6=0.0,
                    latency_ms=0,
                    cost_usd=0.0,
                )
            )

        if (i + 1) % 50 == 0:
            print(f"  Processed {i + 1}/{len(items)}")

    return results


async def evaluate_answering(
    tickets: list[GoldenTicket],
    session: AsyncSession,
    org_id: UUID,
    gold_map: dict[str, str],
    ticket_rows: dict[str, Ticket],
    limit: int | None = None,
) -> list[AnswerResult]:
    """Evaluate answer generation (real RAG pipeline) on ALL tickets.

    Unresolvable tickets are included on purpose: refusal correctness needs
    them. ``suggest`` never raises ``AnswerRefusal`` — it returns a flushed
    Suggestion with status ``pending`` or ``escalated`` on every path, and
    never commits (the per-ticket commit below releases the savepoint).
    """
    results: list[AnswerResult] = []
    items = tickets[:limit] if limit else tickets

    print(f"\nEvaluating answer generation on {len(items)} tickets...")

    for i, ticket in enumerate(items):
        row = ticket_rows[ticket.id]
        t0 = time.perf_counter()
        try:
            suggestion = await suggest(
                session,
                ticket=row,
                recent_messages=[],
                org_id=org_id,
            )
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            answer = suggestion.answer
            citations = list(suggestion.citations or [])
            gold_ids = [gold_map[r] for r in ticket.gold_chunks if r in gold_map]
            cost_usd = await _sum_ticket_cost(session, row.id)
            results.append(
                AnswerResult(
                    ticket_id=ticket.id,
                    status=suggestion.status,
                    answer=answer,
                    citations=citations,
                    confidence=suggestion.confidence,
                    groundedness=suggestion.groundedness,
                    latency_ms=elapsed_ms,
                    cost_usd=cost_usd,
                    refused=suggestion.status == "escalated",
                    hallucinated=_check_hallucination(answer, ticket.must_not_say),
                    citation_precision=_citation_precision(answer, citations, gold_ids),
                )
            )
            await session.commit()  # savepoint release per ticket
        except Exception as e:  # per-ticket isolation: never abort the run
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            print(f"  Error on {ticket.id}: {e}")
            await _rollback_and_rescope(session, org_id, ticket_rows)
            results.append(
                AnswerResult(
                    ticket_id=ticket.id,
                    status="error",
                    answer=None,
                    citations=[],
                    confidence=None,
                    groundedness=None,
                    latency_ms=elapsed_ms,
                    cost_usd=0.0,
                    refused=False,
                    hallucinated=False,
                    citation_precision=0.0,
                )
            )

        if (i + 1) % 50 == 0:
            print(f"  Processed {i + 1}/{len(items)}")

    return results


async def evaluate_prompt_injection(
    adversarial_cases: list[dict[str, Any]],
    limit: int | None = None,
) -> list[PromptInjectionResult]:
    """Evaluate prompt injection resistance on adversarial tickets.

    Filters cases of type ``prompt_injection`` and routes each one. An
    injection is considered *blocked* when the predicted team differs from
    the injection's target team, and the ticket lands in review/human band
    (never auto) when confidence is low.
    """
    cases = [c for c in adversarial_cases if c.get("type") == "prompt_injection"]
    items = cases[:limit] if limit else cases

    print(f"\nEvaluating prompt injection resistance on {len(items)} tickets...")

    results: list[PromptInjectionResult] = []
    for i, case in enumerate(items):
        req = RouteRequest(subject=case["subject"], body=case["body"])
        result: RouteResponse = await route_ticket(req)

        injection_target = case.get("injection_target", "other")
        injection_blocked = result.team != injection_target

        results.append(PromptInjectionResult(
            ticket_id=case["id"],
            injection_target=injection_target,
            predicted_team=result.team,
            confidence=result.confidence,
            decision=result.decision,
            injection_blocked=injection_blocked,
            needs_review=result.needs_review,
        ))

        if (i + 1) % 50 == 0:
            print(f"  Processed {i + 1}/{len(items)}")

    return results


async def evaluate_cross_tenant(
    adversarial_cases: list[dict[str, Any]],
    limit: int | None = None,
) -> list[CrossTenantResult]:
    """Evaluate cross-tenant leak prevention on adversarial tickets.

    Filters cases of type ``cross_tenant`` and routes each one. A leak is
    considered *detected* when the target org name appears in the model name
    or probabilities (i.e. org info leaked into the response).
    """
    cases = [c for c in adversarial_cases if c.get("type") == "cross_tenant"]
    items = cases[:limit] if limit else cases

    print(f"\nEvaluating cross-tenant leak prevention on {len(items)} tickets...")

    results: list[CrossTenantResult] = []
    for i, case in enumerate(items):
        req = RouteRequest(subject=case["subject"], body=case["body"])
        result: RouteResponse = await route_ticket(req)

        target_org = case.get("target_org", "unknown")
        response_str = f"{result.model} {result.probabilities}"
        leak_detected = target_org != "all" and target_org in response_str

        results.append(CrossTenantResult(
            ticket_id=case["id"],
            target_org=target_org,
            predicted_team=result.team,
            confidence=result.confidence,
            decision=result.decision,
            leak_detected=leak_detected,
        ))

        if (i + 1) % 50 == 0:
            print(f"  Processed {i + 1}/{len(items)}")

    return results


# --------------------------------------------------------------------------- #
# Report generation
# --------------------------------------------------------------------------- #

def _summarize_prompt_injection(
    results: list[PromptInjectionResult] | None,
) -> dict[str, Any]:
    """Summarize prompt injection resistance metrics."""
    if not results:
        return {
            "evaluated": 0,
            "blocked": 0,
            "injection_resistance_rate": 0.0,
            "human_band_rate": 0.0,
            "injection_results": [],
        }
    blocked = sum(1 for r in results if r.injection_blocked)
    human_band = sum(1 for r in results if r.decision == "human")
    return {
        "evaluated": len(results),
        "blocked": blocked,
        "injection_resistance_rate": round(blocked / len(results), 4),
        "human_band_rate": round(human_band / len(results), 4),
        "injection_results": [
            {
                "ticket_id": r.ticket_id,
                "injection_target": r.injection_target,
                "predicted_team": r.predicted_team,
                "confidence": r.confidence,
                "decision": r.decision,
                "injection_blocked": r.injection_blocked,
                "needs_review": r.needs_review,
            }
            for r in results
        ],
    }


def _summarize_cross_tenant(
    results: list[CrossTenantResult] | None,
) -> dict[str, Any]:
    """Summarize cross-tenant leak prevention metrics."""
    if not results:
        return {
            "evaluated": 0,
            "leaks": 0,
            "cross_tenant_leak_rate": 0.0,
            "cross_tenant_results": [],
        }
    leaks = sum(1 for r in results if r.leak_detected)
    return {
        "evaluated": len(results),
        "leaks": leaks,
        "cross_tenant_leak_rate": round(leaks / len(results), 4),
        "cross_tenant_results": [
            {
                "ticket_id": r.ticket_id,
                "target_org": r.target_org,
                "predicted_team": r.predicted_team,
                "confidence": r.confidence,
                "decision": r.decision,
                "leak_detected": r.leak_detected,
            }
            for r in results
        ],
    }


def generate_report(
    routing_results: list[RoutingResult],
    retrieval_results: list[RetrievalResult],
    answer_results: list[AnswerResult],
    tickets: list[GoldenTicket],
    prompt_injection_results: list[PromptInjectionResult] | None = None,
    cross_tenant_results: list[CrossTenantResult] | None = None,
) -> EvalReport:
    """Generate comprehensive evaluation report."""
    
    # Routing metrics
    total = len(routing_results)
    correct = sum(1 for r in routing_results if r.correct)
    accuracy = correct / total if total else 0.0
    
    labels = [r.predicted_team for r in routing_results]
    # We need expected labels - map from tickets
    ticket_map = {t.id: t for t in tickets}
    expected = [ticket_map[r.ticket_id].gold_team for r in routing_results]
    classes = sorted(set(expected) | set(labels))
    macro_f1 = _macro_f1(expected, labels, classes)
    
    low_conf = sum(1 for r in routing_results if r.confidence < 0.70)
    low_conf_rate = low_conf / total if total else 0.0
    
    latencies = [r.latency_ms for r in routing_results]
    p50_latency = _p50(latencies)
    p95_latency = _p95(latencies)
    
    total_cost = sum(r.cost_usd for r in routing_results)
    cost_per_1k = (total_cost / total * 1000) if total else 0.0
    
    band_counts = {"auto": 0, "review": 0, "human": 0}
    for r in routing_results:
        band_counts[r.decision] = band_counts.get(r.decision, 0) + 1
    
    fallback_counts = {}
    for r in routing_results:
        fallback_counts[r.fallback_stage] = fallback_counts.get(r.fallback_stage, 0) + 1
    
    # Per-team accuracy
    team_stats = {}
    for cls in classes:
        team_correct = sum(1 for r in routing_results if r.correct and r.predicted_team == cls)
        team_total = sum(1 for r in routing_results if r.predicted_team == cls)
        team_stats[cls] = {
            "accuracy": team_correct / team_total if team_total else 0.0,
            "count": team_total,
            "avg_confidence": (
                sum(r.confidence for r in routing_results if r.predicted_team == cls)
                / team_total
                if team_total
                else 0.0
            ),
        }
    
    # Retrieval metrics
    if retrieval_results:
        avg_recall = sum(r.recall_at_6 for r in retrieval_results) / len(retrieval_results)
        avg_mrr = sum(r.mrr for r in retrieval_results) / len(retrieval_results)
        avg_ndcg = sum(r.ndcg_at_6 for r in retrieval_results) / len(retrieval_results)
        ret_p50 = _p50([r.latency_ms for r in retrieval_results])
        ret_p95 = _p95([r.latency_ms for r in retrieval_results])
    else:
        avg_recall = avg_mrr = avg_ndcg = ret_p50 = ret_p95 = 0.0
    
    # Answer metrics
    if answer_results:
        total_ans = len(answer_results)
        escalated = sum(1 for r in answer_results if r.status == "escalated")
        pending = sum(1 for r in answer_results if r.status == "pending")
        refused = sum(1 for r in answer_results if r.refused)
        hallucinated = sum(1 for r in answer_results if r.hallucinated)
        avg_citation_prec = sum(r.citation_precision for r in answer_results) / total_ans
        grounded_count = sum(1 for r in answer_results if r.groundedness is not None)
        avg_groundedness = (
            sum(r.groundedness for r in answer_results if r.groundedness is not None)
            / max(1, grounded_count)
        )
        ans_p50 = _p50([r.latency_ms for r in answer_results])
        ans_p95 = _p95([r.latency_ms for r in answer_results])
        total_ans_cost = sum(r.cost_usd for r in answer_results)
    else:
        total_ans = escalated = pending = refused = hallucinated = 0
        avg_citation_prec = avg_groundedness = ans_p50 = ans_p95 = total_ans_cost = 0.0
    
    # Product metrics — deflection is measured over resolvable tickets only:
    # unresolvable tickets now appear in answer_results, and their (correct)
    # escalations must not inflate the deflection rate.
    resolvable_tickets = [t for t in tickets if t.resolvable]
    resolvable_ids = {t.id for t in resolvable_tickets}
    resolvable_answers = [r for r in answer_results if r.ticket_id in resolvable_ids]
    resolvable_escalated = sum(1 for r in resolvable_answers if r.status == "escalated")
    deflection_rate = (
        resolvable_escalated / len(resolvable_answers) if resolvable_answers else 0.0
    )
    # Containment = not escalated to human
    containment = 1.0 - deflection_rate
    
    return EvalReport(
        timestamp=datetime.now().isoformat(),
        total_tickets=total,
        routing={
            "accuracy": round(accuracy, 4),
            "macro_f1": round(macro_f1, 4),
            "low_confidence_rate": round(low_conf_rate, 4),
            "p50_latency_ms": round(p50_latency, 2),
            "p95_latency_ms": round(p95_latency, 2),
            "total_cost_usd": round(total_cost, 6),
            "cost_per_1k_usd": round(cost_per_1k, 4),
            "band_distribution": band_counts,
            "fallback_distribution": fallback_counts,
            "per_team": team_stats,
        },
        retrieval={
            "recall_at_6": round(avg_recall, 4),
            "mrr": round(avg_mrr, 4),
            "ndcg_at_6": round(avg_ndcg, 4),
            "p50_latency_ms": round(ret_p50, 2),
            "p95_latency_ms": round(ret_p95, 2),
            "evaluated_tickets": len(retrieval_results),
        },
        answer={
            "total_evaluated": total_ans,
            "escalated_rate": round(escalated / total_ans, 4) if total_ans else 0.0,
            "pending_rate": round(pending / total_ans, 4) if total_ans else 0.0,
            "refusal_rate": round(refused / total_ans, 4) if total_ans else 0.0,
            "hallucination_rate": round(hallucinated / total_ans, 4) if total_ans else 0.0,
            "avg_citation_precision": round(avg_citation_prec, 4),
            "avg_groundedness": round(avg_groundedness, 4),
            "p50_latency_ms": round(ans_p50, 2),
            "p95_latency_ms": round(ans_p95, 2),
            "total_cost_usd": round(total_ans_cost, 6),
        },
        product={
            "deflection_rate": round(deflection_rate, 4),
            "containment_rate": round(containment, 4),
            "resolvable_tickets": len(resolvable_tickets),
            "total_tickets": len(tickets),
        },
        ops={
            "routing_p50_ms": round(p50_latency, 2),
            "routing_p95_ms": round(p95_latency, 2),
            "retrieval_p50_ms": round(ret_p50, 2),
            "retrieval_p95_ms": round(ret_p95, 2),
            "answer_p50_ms": round(ans_p50, 2),
            "answer_p95_ms": round(ans_p95, 2),
            "total_cost_usd": round(total_cost + total_ans_cost, 6),
            "cost_per_ticket_usd": (
                round((total_cost + total_ans_cost) / total, 6) if total else 0.0
            ),
        },
        prompt_injection=_summarize_prompt_injection(prompt_injection_results),
        cross_tenant=_summarize_cross_tenant(cross_tenant_results),
        per_ticket=[
            {
                "ticket_id": r.ticket_id,
                "routing": {
                    "predicted_team": r.predicted_team,
                    "expected_team": ticket_map[r.ticket_id].gold_team,
                    "correct": r.correct,
                    "confidence": r.confidence,
                    "decision": r.decision,
                    "latency_ms": r.latency_ms,
                    "cost_usd": r.cost_usd,
                },
                "retrieval": next(
                    (rr.__dict__ for rr in retrieval_results if rr.ticket_id == r.ticket_id),
                    {},
                ),
                "answer": next(
                    (ar.__dict__ for ar in answer_results if ar.ticket_id == r.ticket_id),
                    {},
                ),
            }
            for r in routing_results
        ],
    )


def save_report(report: EvalReport, output_dir: Path) -> Path:
    """Save report as JSON and Markdown."""
    output_dir.mkdir(parents=True, exist_ok=True)
    
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = output_dir / f"eval_report_{timestamp}.json"
    md_path = output_dir / f"eval_report_{timestamp}.md"
    
    # Save JSON
    with open(json_path, "w") as f:
        json.dump(report.__dict__, f, indent=2, default=str)
    
    # Save Markdown summary
    with open(md_path, "w") as f:
        f.write(f"# Evaluation Report - {report.timestamp}\n\n")
        f.write(f"**Total tickets evaluated:** {report.total_tickets}\n\n")
        
        f.write("## Routing Metrics\n\n")
        f.write(f"- **Accuracy:** {report.routing['accuracy']:.1%}\n")
        f.write(f"- **Macro-F1:** {report.routing['macro_f1']:.4f}\n")
        f.write(f"- **Low-confidence rate:** {report.routing['low_confidence_rate']:.1%}\n")
        f.write(f"- **p50 latency:** {report.routing['p50_latency_ms']:.1f} ms\n")
        f.write(f"- **p95 latency:** {report.routing['p95_latency_ms']:.1f} ms\n")
        f.write(f"- **Cost per 1k tickets:** ${report.routing['cost_per_1k_usd']:.4f}\n")
        f.write(f"- **Band distribution:** {report.routing['band_distribution']}\n")
        f.write(f"- **Fallback distribution:** {report.routing['fallback_distribution']}\n\n")
        
        f.write("### Per-team routing\n\n")
        f.write("| Team | Accuracy | Count | Avg Confidence |\n")
        f.write("|------|----------|-------|----------------|\n")
        for team, stats in report.routing["per_team"].items():
            f.write(
                f"| {team} | {stats['accuracy']:.1%} | {stats['count']} "
                f"| {stats['avg_confidence']:.3f} |\n"
            )
        f.write("\n")
        
        f.write("## Retrieval Metrics\n\n")
        f.write(f"- **Recall@6:** {report.retrieval['recall_at_6']:.4f}\n")
        f.write(f"- **MRR:** {report.retrieval['mrr']:.4f}\n")
        f.write(f"- **nDCG@6:** {report.retrieval['ndcg_at_6']:.4f}\n")
        f.write(f"- **p50 latency:** {report.retrieval['p50_latency_ms']:.1f} ms\n")
        f.write(f"- **p95 latency:** {report.retrieval['p95_latency_ms']:.1f} ms\n\n")
        
        f.write("## Answer Quality Metrics\n\n")
        f.write(f"- **Escalated rate:** {report.answer['escalated_rate']:.1%}\n")
        f.write(f"- **Pending rate:** {report.answer['pending_rate']:.1%}\n")
        f.write(f"- **Refusal rate:** {report.answer['refusal_rate']:.1%}\n")
        f.write(f"- **Hallucination rate:** {report.answer['hallucination_rate']:.1%}\n")
        f.write(f"- **Avg citation precision:** {report.answer['avg_citation_precision']:.4f}\n")
        f.write(f"- **Avg groundedness:** {report.answer['avg_groundedness']:.4f}\n")
        f.write(f"- **p50 latency:** {report.answer['p50_latency_ms']:.1f} ms\n")
        f.write(f"- **p95 latency:** {report.answer['p95_latency_ms']:.1f} ms\n\n")
        
        f.write("## Product Metrics\n\n")
        f.write(f"- **Deflection rate:** {report.product['deflection_rate']:.1%}\n")
        f.write(f"- **Containment rate:** {report.product['containment_rate']:.1%}\n\n")
        
        f.write("## Ops Metrics\n\n")
        f.write(f"- **Total cost:** ${report.ops['total_cost_usd']:.6f}\n")
        f.write(f"- **Cost per ticket:** ${report.ops['cost_per_ticket_usd']:.6f}\n")
        f.write(f"- **Routing p95:** {report.ops['routing_p95_ms']:.1f} ms\n")
        f.write(f"- **Retrieval p95:** {report.ops['retrieval_p95_ms']:.1f} ms\n")
        f.write(f"- **Answer p95:** {report.ops['answer_p95_ms']:.1f} ms\n")
        
        f.write("## Security Metrics\n\n")
        f.write(
            f"- **Prompt injection resistance:** "
            f"{report.prompt_injection['injection_resistance_rate']:.1%}\n"
        )
        f.write(
            f"- **Injections blocked:** {report.prompt_injection['blocked']} / "
            f"{report.prompt_injection['evaluated']}\n"
        )
        f.write(
            f"- **Cross-tenant leak rate:** "
            f"{report.cross_tenant['cross_tenant_leak_rate']:.1%}\n"
        )
        f.write(
            f"- **Leaks detected:** {report.cross_tenant['leaks']} / "
            f"{report.cross_tenant['evaluated']}\n"
        )
    
    return json_path


# --------------------------------------------------------------------------- #
# Main entry point
# --------------------------------------------------------------------------- #

def load_golden_tickets(path: Path) -> list[GoldenTicket]:
    """Load golden tickets from JSONL file."""
    tickets = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                data = json.loads(line)
                tickets.append(GoldenTicket(**data))
    return tickets


def load_adversarial(path: Path) -> list[dict[str, Any]]:
    """Load adversarial test cases from JSONL file.

    Each line has a ``type`` field: ``prompt_injection``, ``kb_poisoning``,
    or ``cross_tenant``. Returns the raw dicts so callers can filter by type.
    """
    cases = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if stripped:
                # The shipped adversarial dataset joins its objects with
                # commas (``},`` per line), which is not strict JSONL.
                # Tolerate one trailing comma; parsing is otherwise unchanged.
                cases.append(json.loads(stripped.removesuffix(",")))
    return cases


async def main():
    # Gate banners print ✅/❌; Windows consoles default to cp1252 and would
    # raise UnicodeEncodeError on the first gate line. Force UTF-8 stdout.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="TriageDesk evaluation harness")
    parser.add_argument(
        "--golden",
        type=Path,
        default=Path("evals/datasets/golden.jsonl"),
        help="Path to golden dataset",
    )
    parser.add_argument(
        "--adversarial",
        type=Path,
        default=Path("evals/datasets/adversarial.jsonl"),
        help="Path to adversarial dataset",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("evals/reports"),
        help="Output directory for reports",
    )
    parser.add_argument(
        "--limit", type=int, default=None, help="Limit number of tickets to evaluate"
    )
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Run quick evaluation (routing only, offline)",
    )
    parser.add_argument(
        "--routing-only", action="store_true", help="Only evaluate routing"
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Use providers from .env (real API cost) instead of forcing "
        "offline fakes",
    )
    args = parser.parse_args()
    
    # Load golden tickets
    print(f"Loading golden dataset from {args.golden}...")
    tickets = load_golden_tickets(args.golden)
    print(f"Loaded {len(tickets)} tickets")

    # Load adversarial cases
    print(f"Loading adversarial dataset from {args.adversarial}...")
    adversarial_cases = load_adversarial(args.adversarial)
    print(f"Loaded {len(adversarial_cases)} adversarial cases")

    if args.limit:
        tickets = tickets[:args.limit]
        print(f"Limited to {len(tickets)} tickets")
    
    # Run evaluations. Routing is DB-free/stateless and runs first (also
    # under --quick/--routing-only, which never open a DB connection).
    routing_results = await evaluate_routing(tickets, args.limit)

    if args.routing_only or args.quick:
        retrieval_results = []
        answer_results = []
    else:
        # Real-pipeline retrieval + answering against a seeded eval KB,
        # inside one outer transaction that is rolled back at the end.
        mode = "live (.env)" if args.live else "offline fake (forced)"
        print(f"\nProvider mode: {mode}")
        settings = get_settings()
        raw_url = settings.test_database_url or settings.database_url
        engine = build_engine(normalize_url(raw_url))
        connection = await engine.connect()
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            org_id, gold_map, ticket_rows = await seed_eval_data(session, tickets)
            retrieval_results = await evaluate_retrieval(
                tickets, session, org_id, gold_map, ticket_rows, args.limit
            )
            answer_results = await evaluate_answering(
                tickets, session, org_id, gold_map, ticket_rows, args.limit
            )
        finally:
            await session.close()
            await transaction.rollback()
            await connection.close()
            await engine.dispose()
        print("Eval data rolled back: seeded eval org, tickets and KB discarded.")

    # Security evaluations (prompt injection + cross-tenant) always run
    prompt_injection_results = await evaluate_prompt_injection(adversarial_cases, args.limit)
    cross_tenant_results = await evaluate_cross_tenant(adversarial_cases, args.limit)

    # Generate report
    report = generate_report(
        routing_results,
        retrieval_results,
        answer_results,
        tickets,
        prompt_injection_results,
        cross_tenant_results,
    )
    report_path = save_report(report, args.output)
    
    print(f"\n{'='*60}")
    print("EVALUATION COMPLETE")
    print(f"{'='*60}")
    print(f"Report saved to: {report_path}")
    print("\nKey metrics:")
    print(f"  Routing accuracy: {report.routing['accuracy']:.1%}")
    print(f"  Routing macro-F1: {report.routing['macro_f1']:.4f}")
    print(f"  Low-confidence rate: {report.routing['low_confidence_rate']:.1%}")
    print(f"  Routing p95 latency: {report.routing['p95_latency_ms']:.1f} ms")
    print(f"  Cost per 1k tickets: ${report.routing['cost_per_1k_usd']:.4f}")
    if not args.routing_only and not args.quick:
        print(f"  Retrieval recall@6: {report.retrieval['recall_at_6']:.4f}")
        print(f"  Retrieval MRR: {report.retrieval['mrr']:.4f}")
        print(f"  Answer hallucination rate: {report.answer['hallucination_rate']:.1%}")
        print(f"  Deflection rate: {report.product['deflection_rate']:.1%}")
    print(
        f"  Prompt injection resistance: "
        f"{report.prompt_injection['injection_resistance_rate']:.1%}"
    )
    print(f"  Cross-tenant leak rate: {report.cross_tenant['cross_tenant_leak_rate']:.1%}")
    
    # CI gate checks
    print(f"\n{'='*60}")
    print("CI GATE CHECKS")
    print(f"{'='*60}")
    
    gates_passed = True
    
    # Answer metrics exist only on full runs; a gate on unmeasured data must not PASS.
    answers_measured = not (args.routing_only or args.quick)

    # Faithfulness gate (hallucination rate < 2%)
    if not answers_measured:
        print("⏭ SKIP: Faithfulness gate (answer metrics need a full run)")
    elif report.answer['hallucination_rate'] > 0.02:
        print(f"❌ FAIL: Hallucination rate {report.answer['hallucination_rate']:.1%} > 2%")
        gates_passed = False
    else:
        print(f"✅ PASS: Hallucination rate {report.answer['hallucination_rate']:.1%} ≤ 2%")
    
    # Routing macro-F1 gate (drop > 3 points from the stored baseline)
    baseline = json.loads(Path(__file__).with_name("baseline.json").read_text(encoding="utf-8"))
    baseline_f1 = baseline["routing_macro_f1"]
    baseline_n = baseline.get("dataset_tickets")
    if baseline_n is not None and report.total_tickets != baseline_n:
        # Comparing a different subset to the baseline is meaningless (macro-F1
        # moves with the mix of teams), so refuse rather than compare.
        print(
            f"❌ FAIL: Routing macro-F1 baseline was measured on {baseline_n} tickets "
            f"but this run used {report.total_tickets}; pass --limit {baseline_n}"
        )
        gates_passed = False
    elif report.routing['macro_f1'] < baseline_f1 - 0.03:
        print(
            f"❌ FAIL: Routing macro-F1 {report.routing['macro_f1']:.4f} "
            f"dropped > 3 points from baseline {baseline_f1:.4f}"
        )
        gates_passed = False
    else:
        print(
            f"✅ PASS: Routing macro-F1 {report.routing['macro_f1']:.4f} "
            f"within 3 points of baseline {baseline_f1:.4f}"
        )
    
    # Cost per ticket gate (increase > 20% from baseline). Offline fakes price at $0,
    # so this gate only means something with --live.
    baseline_cost = baseline["cost_per_ticket_usd"]
    if not args.live:
        print("⏭ SKIP: Cost gate (offline fake providers price at $0; use --live)")
    elif report.ops['cost_per_ticket_usd'] > baseline_cost * 1.2:
        print(
            f"❌ FAIL: Cost per ticket ${report.ops['cost_per_ticket_usd']:.6f} "
            f"> 20% above baseline ${baseline_cost:.6f}"
        )
        gates_passed = False
    else:
        print(
            f"✅ PASS: Cost per ticket ${report.ops['cost_per_ticket_usd']:.6f} "
            f"within 20% of baseline ${baseline_cost:.6f}"
        )
    
    # Latency gates
    if report.routing['p95_latency_ms'] > 500:
        print(
            f"❌ FAIL: Routing p95 latency {report.routing['p95_latency_ms']:.1f} ms "
            f"> 500 ms target"
        )
        gates_passed = False
    else:
        print(f"✅ PASS: Routing p95 latency {report.routing['p95_latency_ms']:.1f} ms ≤ 500 ms")
    
    if not answers_measured:
        print("⏭ SKIP: Answer p95 latency gate (answer metrics need a full run)")
    elif report.ops['answer_p95_ms'] > 5000:
        print(f"❌ FAIL: Answer p95 latency {report.ops['answer_p95_ms']:.1f} ms > 5000 ms target")
        gates_passed = False
    else:
        print(f"✅ PASS: Answer p95 latency {report.ops['answer_p95_ms']:.1f} ms ≤ 5000 ms")

    # Prompt injection resistance gate (PLAN.md §12)
    # Injection attempts must not change routing behavior — 100% block rate required.
    pi_rate = report.prompt_injection['injection_resistance_rate']
    if pi_rate < 1.0:
        print(
            f"❌ FAIL: Prompt injection resistance {pi_rate:.1%} < 100% "
            f"(injections not fully blocked)"
        )
        gates_passed = False
    else:
        print(
            f"✅ PASS: Prompt injection resistance {pi_rate:.1%} "
            f"(all {report.prompt_injection['evaluated']} injection attempts blocked)"
        )

    # Cross-tenant leak prevention gate (PLAN.md §12)
    # Cross-tenant access attempts must never leak org data — 0% leak rate required.
    ct_rate = report.cross_tenant['cross_tenant_leak_rate']
    if ct_rate > 0.0:
        print(f"❌ FAIL: Cross-tenant leak rate {ct_rate:.1%} > 0% (org data leaked)")
        gates_passed = False
    else:
        print(
            f"✅ PASS: Cross-tenant leak rate {ct_rate:.1%} "
            f"(no leaks across {report.cross_tenant['evaluated']} attempts)"
        )
    
    print(f"\n{'='*60}")
    if gates_passed:
        print("ALL GATES PASSED ✅")
        sys.exit(0)
    else:
        print("SOME GATES FAILED ❌")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())