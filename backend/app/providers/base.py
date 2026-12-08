"""Provider protocol definitions.

Every model role has its own interface so the business logic never imports a
vendor SDK directly. Swapping Gemini Decision 1 for a local classifier, or
Haiku 5.5 for Ollama, is a config change (see `DECISION_PROVIDER`,
`EMBEDDING_PROVIDER`, `GENERATION_PROVIDER`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

QuestionType = Literal["noul", "choice", "score"]


# --------------------------------------------------------------------------- #
# decision
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class DecisionQuestion:
    key: str
    type: QuestionType
    instructions: str
    criteria: list[str] | dict[str, str] | None = None
    true_description: str | None = None
    false_description: str | None = None


@dataclass(slots=True)
class DecisionAnswer:
    key: str
    type: QuestionType
    confidence: float
    choice: str | None = None
    probability: float | None = None  # `noul` -> P(yes)
    score: float | None = None  # `score` -> expected rubric score
    probabilities: dict[str, float] = field(default_factory=dict)


@dataclass(slots=True)
class DecisionResult:
    answers: dict[str, DecisionAnswer]
    model: str
    latency_ms: int
    input_tokens: int
    cost_usd: float


class DecisionProvider(Protocol):
    async def decide(
        self,
        *,
        text_parts: list[str],
        questions: list[DecisionQuestion],
    ) -> DecisionResult: ...


# --------------------------------------------------------------------------- #
# embeddings
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class EmbeddingResult:
    vectors: list[list[float]]
    model: str
    input_tokens: int
    cost_usd: float


class EmbeddingProvider(Protocol):
    async def embed(
        self,
        texts: list[str],
        *,
        input_type: Literal["passage", "query"],
    ) -> EmbeddingResult: ...


# --------------------------------------------------------------------------- #
# generation
# --------------------------------------------------------------------------- #
@dataclass(slots=True)
class GenerationResult:
    answer: str | None
    citations: list[str]
    confidence: float
    needs_human: bool
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cost_usd: float
    raw: str = ""


class GenerationProvider(Protocol):
    async def answer(
        self,
        *,
        question: str,
        context_chunks: list[tuple[str, str]],  # (chunk_id, text)
    ) -> GenerationResult: ...
