"""Offline provider — deterministic, no network, no keys.

This is the default (see `.env`: `*_PROVIDER=fake`) so the app and the test
suite run on a fresh clone before anyone signs up for API access.
"""

from __future__ import annotations

import hashlib
import re

from app.providers.base import (
    DecisionAnswer,
    DecisionQuestion,
    DecisionResult,
    EmbeddingResult,
    GenerationResult,
)

_TEAM_KEYWORDS = {
    "billing": ("invoice", "charge", "refund", "payment", "subscription", "billing"),
    "account": ("login", "password", "sign in", "profile", "permission", "delete account"),
    "technical": ("error", "bug", "crash", "api", "integration", "latency", "500"),
    "shipping_ops": ("delivery", "tracking", "shipment", "return", "address"),
    "sales": ("demo", "quote", "pricing plan", "partnership", "pre-sales"),
}


def _fake_vector(text: str) -> list[float]:
    """Stable pseudo-embedding: seeded by content hash, L2-normalised."""
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    scale = 1.0 / 255.0
    dims = 1536
    raw = [((digest[i % len(digest)] * 257) % 512) * scale - 1.0 for i in range(dims)]
    norm = sum(v * v for v in raw) ** 0.5 or 1.0
    return [v / norm for v in raw]


class FakeDecisionProvider:
    async def decide(
        self,
        *,
        text_parts: list[str],
        questions: list[DecisionQuestion],
    ) -> DecisionResult:
        text = " ".join(text_parts).lower()
        answers: dict[str, DecisionAnswer] = {}

        for question in questions:
            if question.type == "choice":
                criteria = question.criteria or list(_TEAM_KEYWORDS)
                options = list(criteria) if isinstance(criteria, (list, dict)) else []
                scores = {
                    opt: sum(1 for kw in _TEAM_KEYWORDS.get(opt, ()) if kw in text)
                    for opt in options
                }
                best = max(scores, key=lambda o: scores[o]) if scores else "other"
                total = sum(scores.values()) or 1
                margin = scores.get(best, 0) / total
                confidence = 0.55 + 0.4 * margin if scores.get(best, 0) else 0.35
                answers[question.key] = DecisionAnswer(
                    key=question.key,
                    type="choice",
                    confidence=round(min(confidence, 0.99), 3),
                    choice=best,
                    probabilities={o: round(s / total, 3) for o, s in scores.items()},
                )

            elif question.type == "noul":
                keyword = "error" if "error" in text else None
                p_yes = 0.82 if any(k in text for k in _TEAM_KEYWORDS["billing"]) else 0.18
                if keyword:
                    p_yes = max(p_yes, 0.62)
                answers[question.key] = DecisionAnswer(
                    key=question.key,
                    type="noul",
                    confidence=round(abs(p_yes - 0.5) * 2 + 0.4, 3),
                    probability=round(p_yes, 3),
                )

            else:  # score
                blocked = sum(
                    w in text for w in ("cannot", "can't", "blocked", "urgent", "asap", "down")
                )
                raw_score = min(3.0, 0.6 + 0.7 * blocked)
                answers[question.key] = DecisionAnswer(
                    key=question.key,
                    type="score",
                    confidence=0.72,
                    score=round(raw_score, 2),
                )

        return DecisionResult(
            answers=answers,
            model="fake-decision",
            latency_ms=3,
            input_tokens=len(text) // 4,
            cost_usd=0.0,
        )


class FakeEmbeddingProvider:
    async def embed(
        self,
        texts: list[str],
        *,
        input_type: str = "passage",
    ) -> EmbeddingResult:
        return EmbeddingResult(
            vectors=[_fake_vector(f"{input_type}:{t}") for t in texts],
            model="fake-embedding",
            input_tokens=sum(len(t) // 4 for t in texts),
            cost_usd=0.0,
        )


class FakeGenerationProvider:
    async def answer(
        self,
        *,
        question: str,
        context_chunks: list[tuple[str, str]],
    ) -> GenerationResult:
        if not context_chunks:
            return GenerationResult(
                answer=None,
                citations=[],
                confidence=0.0,
                needs_human=True,
                model="fake-generation",
                input_tokens=0,
                output_tokens=0,
                latency_ms=2,
                cost_usd=0.0,
                raw='{"answer": null, "reason": "insufficient_context"}',
            )

        chunk_id, text = context_chunks[0]
        snippet = re.sub(r"\s+", " ", text).strip()[:280]
        return GenerationResult(
            answer=f"{snippet} [1]",
            citations=[chunk_id],
            confidence=0.71,
            needs_human=False,
            model="fake-generation",
            input_tokens=sum(len(t) // 4 for _, t in context_chunks),
            output_tokens=len(snippet) // 4,
            latency_ms=4,
            cost_usd=0.0,
        )
