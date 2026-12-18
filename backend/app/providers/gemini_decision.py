"""Gemini Decisions API adapter (`gemini-decision-1`).

Role: routing, severity, churn risk, in-scope, duplicate verification and the
groundedness gate. This model produces **zero output tokens** and returns
calibrated confidence — never use it to write the answer.

Docs: https://ai.google.dev/gemini-api/docs/decisions-api

NOTE: the request/response envelope below follows the shape described in
PLAN.md §5.2. Verify the exact wire format against the live docs before
pointing this at production — the Decisions API was still `v1beta` at the time
of writing.
"""

from __future__ import annotations

import logging
import time

import httpx

from app.providers.base import (
    DecisionAnswer,
    DecisionQuestion,
    DecisionResult,
)
from app.services.pricing import ModelPrice, estimate_cost

logger = logging.getLogger(__name__)


class GeminiDecisionProvider:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model_id: str,
        price: ModelPrice | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model_id = model_id
        self._price = price
        self._url = f"{self._base_url}/models/{model_id}:decide"

    def _question_payload(self, question: DecisionQuestion) -> dict:
        payload: dict = {
            "type": question.type,
            "instructions": question.instructions,
        }
        if question.criteria is not None:
            payload["criteria"] = question.criteria
        if question.true_description is not None:
            payload["true_description"] = question.true_description
        if question.false_description is not None:
            payload["false_description"] = question.false_description
        return payload

    async def decide(
        self,
        *,
        text_parts: list[str],
        questions: list[DecisionQuestion],
    ) -> DecisionResult:
        if not self._api_key:
            raise RuntimeError("GEMINI_API_KEY is not set")

        body = {
            "input": [{"type": "text", "text": part} for part in text_parts],
            "questions": {q.key: self._question_payload(q) for q in questions},
        }

        started = time.perf_counter()
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(
                self._url,
                params={"key": self._api_key},
                json=body,
            )
        latency_ms = int((time.perf_counter() - started) * 1000)

        if response.status_code >= 400:
            logger.error("Gemini Decisions error %s: %s", response.status_code, response.text)
            response.raise_for_status()

        data = response.json()
        raw_answers = data.get("answers") or data.get("results") or {}

        answers: dict[str, DecisionAnswer] = {}
        for question in questions:
            item = raw_answers.get(question.key, {})
            answers[question.key] = DecisionAnswer(
                key=question.key,
                type=question.type,
                confidence=float(item.get("confidence", 0.0)),
                choice=item.get("choice"),
                probability=item.get("probability"),
                score=item.get("score"),
                probabilities=item.get("probabilities") or {},
            )

        usage = data.get("usage_metadata", {})
        input_tokens = int(usage.get("prompt_token_count", 0))
        return DecisionResult(
            answers=answers,
            model=self._model_id,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            cost_usd=estimate_cost(
                self._model_id, input_tokens, 0, price=self._price
            ),
            calibrated=True,
        )
