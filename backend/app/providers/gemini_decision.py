"""Gemini decision adapter.

Two wire formats, chosen by model id:

* ``gemini-decision-*`` -> the native Decisions endpoint (``POST /decisions`` with ``model`` in
  the body): calibrated probabilities, zero output tokens. Verified live on a standard key.
  Docs: https://ai.google.dev/gemini-api/docs/decisions-api
* any other model (``gemini-2.5-flash`` ...) -> ``generateContent`` in JSON mode with a
  response schema. The probabilities are the model's own report, so the result is
  ``calibrated=False`` and routing caps it at the ``review`` band (plan §8.6).

The API key travels in the ``x-goog-api-key`` header, never the URL: ``httpx`` puts the full
URL in its exception text, and a ``?key=`` there leaked the key into the admin UI. Error
messages built here carry the status and Google's own message only.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import httpx

from app.providers.base import (
    DecisionContractError,
    DecisionQuestion,
    DecisionResult,
    ProviderUnavailableError,
)
from app.providers.decision_json import answers_from_json, choice_options, decision_prompt
from app.services.pricing import ModelPrice, estimate_cost

logger = logging.getLogger(__name__)

NATIVE_PREFIX = "gemini-decision"


def is_native_decision_model(model_id: str) -> bool:
    """True for the calibrated Decisions-API models (see the module docstring)."""
    return model_id.lower().startswith(NATIVE_PREFIX)


class GeminiDecisionProvider:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model_id: str,
        price: ModelPrice | None = None,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model_id = model_id
        self._price = price
        self._timeout = timeout
        self._transport = transport
        self._native = is_native_decision_model(model_id)
        self._url = (
            f"{self._base_url}/decisions"
            if self._native
            else f"{self._base_url}/models/{model_id}:generateContent"
        )

    # ------------------------------------------------------------------ #
    async def decide(
        self,
        *,
        text_parts: list[str],
        questions: list[DecisionQuestion],
    ) -> DecisionResult:
        if not self._api_key:
            raise ProviderUnavailableError("Gemini API key is not configured")
        started = time.perf_counter()
        body = (
            self._native_body(text_parts, questions)
            if self._native
            else self._generate_body(text_parts, questions)
        )
        data = await self._post(body)
        latency_ms = int((time.perf_counter() - started) * 1000)
        if self._native:
            return self._native_result(data, questions, latency_ms)
        return self._generate_result(data, questions, latency_ms)

    async def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        try:
            client_args = {"timeout": self._timeout, "transport": self._transport}
            async with httpx.AsyncClient(**client_args) as client:
                response = await client.post(
                    self._url, json=body, headers={"x-goog-api-key": self._api_key}
                )
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(
                f"Gemini request failed: {type(exc).__name__}"
            ) from exc
        if response.status_code >= 400:
            message = _google_error(response)
            logger.error("Gemini %s for %s: %s", response.status_code, self._model_id, message)
            hint = (
                f" Model {self._model_id!r} is not available for this API key."
                if response.status_code == 404
                else ""
            )
            raise ProviderUnavailableError(
                f"Gemini returned HTTP {response.status_code}: {message}{hint}".strip()
            )
        return dict(response.json())

    # ------------------------------------------------------------------ #
    # native Decisions endpoint
    # ------------------------------------------------------------------ #
    @staticmethod
    def _question_payload(question: DecisionQuestion) -> dict[str, Any]:
        payload: dict[str, Any] = {"type": question.type, "instructions": question.instructions}
        if question.type == "noul" and (
            question.true_description is not None or question.false_description is not None
        ):
            # Decisions API takes yes/no meanings inside ``criteria``; top-level fields get a 400.
            payload["criteria"] = {
                k: v
                for k, v in (
                    ("true_description", question.true_description),
                    ("false_description", question.false_description),
                )
                if v is not None
            }
        elif question.criteria is not None:
            payload["criteria"] = question.criteria
        return payload

    def _native_body(self, text_parts: list[str], questions: list[DecisionQuestion]) -> dict:
        return {
            "model": self._model_id,
            "input": "\n\n".join(text_parts),
            "questions": {q.key: self._question_payload(q) for q in questions},
        }

    def _native_result(
        self, data: dict[str, Any], questions: list[DecisionQuestion], latency_ms: int
    ) -> DecisionResult:
        raw = data.get("answers") or data.get("results") or {}
        usage = data.get("usage") or data.get("usage_metadata") or data.get("usageMetadata") or {}
        input_tokens = int(
            usage.get("total_input_tokens")
            or usage.get("prompt_token_count")
            or usage.get("promptTokenCount")
            or 0
        )
        return DecisionResult(
            answers=answers_from_json(raw, questions),
            model=self._model_id,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            cost_usd=estimate_cost(self._model_id, input_tokens, 0, price=self._price),
            calibrated=True,
        )

    # ------------------------------------------------------------------ #
    # generateContent in JSON mode
    # ------------------------------------------------------------------ #
    @staticmethod
    def _response_schema(questions: list[DecisionQuestion]) -> dict[str, Any]:
        """Gemini's OpenAPI-subset schema: no ``additionalProperties``, so every option of a
        choice question is spelled out as its own probability property."""
        number = {"type": "NUMBER"}
        properties: dict[str, Any] = {}
        for question in questions:
            fields: dict[str, Any] = {"confidence": number}
            if question.type == "choice":
                options = choice_options(question)
                fields["choice"] = {"type": "STRING", "enum": options}
                fields["probabilities"] = {
                    "type": "OBJECT",
                    "properties": {option: number for option in options},
                    "required": options,
                }
            elif question.type == "noul":
                fields["probability"] = number
            else:
                fields["score"] = number
            properties[question.key] = {
                "type": "OBJECT",
                "properties": fields,
                "required": list(fields),
            }
        return {"type": "OBJECT", "properties": properties, "required": list(properties)}

    def _generate_body(self, text_parts: list[str], questions: list[DecisionQuestion]) -> dict:
        prompt = decision_prompt("\n\n".join(text_parts), questions)
        return {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": self._response_schema(questions),
                "temperature": 0,
            },
        }

    def _generate_result(
        self, data: dict[str, Any], questions: list[DecisionQuestion], latency_ms: int
    ) -> DecisionResult:
        try:
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(text)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            reason = (data.get("candidates") or [{}])[0].get("finishReason", "no candidate")
            raise DecisionContractError(
                f"{self._model_id} returned no usable JSON (finish reason: {reason})"
            ) from exc
        if not isinstance(parsed, dict):
            raise DecisionContractError(f"{self._model_id} returned JSON that is not an object")

        usage = data.get("usageMetadata") or {}
        input_tokens = int(usage.get("promptTokenCount", 0))
        output_tokens = int(usage.get("candidatesTokenCount", 0)) + int(
            usage.get("thoughtsTokenCount", 0)
        )
        return DecisionResult(
            answers=answers_from_json(parsed, questions),
            model=self._model_id,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            cost_usd=estimate_cost(self._model_id, input_tokens, output_tokens, price=self._price),
            calibrated=False,
        )


def _google_error(response: httpx.Response) -> str:
    """Google's own error message, trimmed. Never the URL, headers or request body."""
    try:
        message = response.json().get("error", {}).get("message")
    except (ValueError, AttributeError):
        message = None
    return str(message or response.reason_phrase or "error")[:200]
