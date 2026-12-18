"""OpenAI-compatible provider adapter.

Implements decision (JSON schema), generation (chat completions), and
embeddings via the OpenAI-compatible REST API. Covers OpenAI, NVIDIA,
Azure OpenAI, vLLM, Ollama, LM Studio, Groq, Together, OpenRouter, and
any self-hosted gateway that implements the same protocol.

Optional request fields (dimensions, input_type, encoding_format) are sent
only when the credential's `extra` flags declare support, to avoid 400 errors
on providers that don't recognize them.
"""

from __future__ import annotations

import time
from typing import Any, Literal

import httpx

from app.providers.base import (
    DecisionAnswer,
    DecisionQuestion,
    DecisionResult,
    EmbeddingResult,
    GenerationResult,
)
from app.services.pricing import ModelPrice, estimate_cost


class OpenAICompatibleProvider:
    """Generic OpenAI-compatible adapter."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model_id: str,
        kind: str = "openai_compatible",
        params: dict[str, object] | None = None,
        extra: dict[str, object] | None = None,
        price: ModelPrice | None = None,
        timeout: int = 30,
    ) -> None:
        """Initialize provider.

        Args:
            base_url: API base URL (e.g., https://api.openai.com/v1)
            api_key: Bearer token
            model_id: Model identifier
            kind: Provider kind (openai/nvidia/azure_openai/openai_compatible)
            params: Per-binding model parameters (temperature, max_tokens)
            extra: Provider-specific flags (supports_dimensions, etc.)
            price: Per-binding price override
            timeout: Request timeout in seconds
        """
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model_id
        self.kind = kind
        self.params = params or {}
        self.extra = extra or {}
        self.price = price
        self.timeout = timeout

    def _param_float(self, key: str, default: float) -> float:
        value = self.params.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        try:
            return float(value) if value is not None else default
        except (TypeError, ValueError):
            return default

    def _param_int(self, key: str, default: int) -> int:
        value = self.params.get(key)
        if isinstance(value, bool):
            return default
        try:
            return int(value) if value is not None else default
        except (TypeError, ValueError):
            return default

    async def embed(
        self,
        texts: list[str],
        *,
        input_type: Literal["passage", "query"] = "passage",
    ) -> EmbeddingResult:
        """Generate embeddings via POST /embeddings.

        Args:
            texts: List of texts to embed
            input_type: Passage (indexing) or query (search)

        Returns:
            EmbeddingResult with vectors

        Raises:
            httpx.HTTPError: On API failure
        """
        payload: dict[str, Any] = {
            "model": self.model,
            "input": texts,
        }

        # Add optional fields only if supported
        if self.extra.get("supports_input_type"):
            payload["input_type"] = input_type
        if self.extra.get("supports_dimensions"):
            # Hardcoded to 1536 to match kb_chunks.embedding vector(1536)
            payload["dimensions"] = 1536
        if self.extra.get("supports_encoding_format"):
            payload["encoding_format"] = "float"

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                f"{self.base_url}/embeddings",
                json=payload,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
            )
            response.raise_for_status()
            data = response.json()

        # Parse response
        vectors = [item["embedding"] for item in data["data"]]
        usage = data.get("usage", {})
        input_tokens = usage.get("prompt_tokens", 0)

        # Cost (uses the per-binding price override when set)
        cost_usd = estimate_cost(self.model, input_tokens, 0, price=self.price)

        return EmbeddingResult(
            vectors=vectors,
            model=self.model,
            input_tokens=input_tokens,
            cost_usd=cost_usd,
        )

    async def answer(
        self,
        *,
        question: str,
        context_chunks: list[tuple[str, str]],
    ) -> GenerationResult:
        """Generate answer via POST /chat/completions.

        Args:
            question: User question
            context_chunks: List of (chunk_id, text) tuples

        Returns:
            GenerationResult with answer and citations
        """
        start_ms = int(time.time() * 1000)

        # Build system prompt
        context_text = "\n\n".join(
            f"[{chunk_id}]\n{text}" for chunk_id, text in context_chunks
        )
        system_prompt = (
            "You are a helpful support agent. Answer the question using ONLY "
            "the provided context. Cite sources as [chunk_id]. If the context "
            "doesn't contain the answer, say so clearly."
        )

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Context:\n\n{context_text}\n\nQuestion: {question}"},
        ]

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": self._param_int("max_tokens", 1024),
            "temperature": self._param_float("temperature", 0.7),
        }

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
            )
            response.raise_for_status()
            data = response.json()

        # Parse response
        answer = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        input_tokens = usage.get("prompt_tokens", 0)
        output_tokens = usage.get("completion_tokens", 0)

        # Extract citations (simple regex for [chunk_id])
        import re

        citations = re.findall(r"\[([^\]]+)\]", answer)

        latency_ms = int(time.time() * 1000) - start_ms
        cost_usd = estimate_cost(
            self.model, input_tokens, output_tokens, price=self.price
        )

        return GenerationResult(
            answer=answer,
            citations=citations,
            confidence=0.85,  # Static for chat models
            needs_human=False,
            model=self.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
            cost_usd=cost_usd,
            raw=answer,
        )

    async def decide(
        self,
        *,
        text_parts: list[str],
        questions: list[DecisionQuestion],
    ) -> DecisionResult:
        """Make decisions via JSON schema mode.

        Args:
            text_parts: Input text segments
            questions: List of questions to answer

        Returns:
            DecisionResult with structured answers

        Note:
            Returns calibrated=False since chat models don't provide
            calibrated probabilities (plan §8.6).
        """
        start_ms = int(time.time() * 1000)

        # Build schema from questions
        schema = self._build_schema(questions)

        # Construct prompt
        text = "\n\n".join(text_parts)
        prompt = self._build_decision_prompt(text, questions)

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_schema", "json_schema": schema},
            "temperature": self._param_float("temperature", 0.3),
        }

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
            )
            response.raise_for_status()
            data = response.json()

        # Parse response
        import json

        raw_json = data["choices"][0]["message"]["content"]
        parsed = json.loads(raw_json)

        # Convert to DecisionAnswer objects
        answers = {}
        for q in questions:
            if q.key not in parsed:
                continue

            answer_data = parsed[q.key]
            answers[q.key] = DecisionAnswer(
                key=q.key,
                type=q.type,
                confidence=answer_data.get("confidence", 0.0),
                choice=answer_data.get("choice"),
                probability=answer_data.get("probability"),
                score=answer_data.get("score"),
                probabilities=answer_data.get("probabilities", {}),
            )

        usage = data.get("usage", {})
        input_tokens = usage.get("prompt_tokens", 0)
        latency_ms = int(time.time() * 1000) - start_ms
        cost_usd = estimate_cost(self.model, input_tokens, 0, price=self.price)

        return DecisionResult(
            answers=answers,
            model=self.model,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            cost_usd=cost_usd,
            calibrated=False,
        )

    def _build_schema(self, questions: list[DecisionQuestion]) -> dict[str, Any]:
        """Build JSON schema for structured output."""
        properties = {}
        for q in questions:
            if q.type == "choice":
                properties[q.key] = {
                    "type": "object",
                    "properties": {
                        "choice": {"type": "string", "enum": list(q.criteria or [])},
                        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                        "probabilities": {
                            "type": "object",
                            "additionalProperties": {"type": "number"},
                        },
                    },
                    "required": ["choice", "confidence", "probabilities"],
                }
            elif q.type == "noul":
                properties[q.key] = {
                    "type": "object",
                    "properties": {
                        "probability": {"type": "number", "minimum": 0, "maximum": 1},
                        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    },
                    "required": ["probability", "confidence"],
                }
            elif q.type == "score":
                properties[q.key] = {
                    "type": "object",
                    "properties": {
                        "score": {"type": "number"},
                        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    },
                    "required": ["score", "confidence"],
                }

        return {
            "name": "decision_response",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": properties,
                "required": [q.key for q in questions],
                "additionalProperties": False,
            },
        }

    def _build_decision_prompt(
        self, text: str, questions: list[DecisionQuestion]
    ) -> str:
        """Build the decision prompt."""
        prompt_parts = [
            "Analyze the following text and answer the questions in structured JSON format.",
            "",
            f"TEXT:\n{text}",
            "",
            "QUESTIONS:",
        ]

        for q in questions:
            prompt_parts.append(f"\n{q.key}:")
            prompt_parts.append(f"  {q.instructions}")
            if q.criteria:
                criteria_list = (
                    q.criteria if isinstance(q.criteria, list) else [str(q.criteria)]
                )
                criteria_str = ", ".join(criteria_list)
                prompt_parts.append(f"  Options: {criteria_str}")

        prompt_parts.append(
            "\nProvide your answers as JSON matching the required schema. "
            "For choice questions, include normalized probabilities for all options."
        )

        return "\n".join(prompt_parts)
