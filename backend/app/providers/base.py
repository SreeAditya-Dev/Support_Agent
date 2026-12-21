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
# provider-level errors (plan §8.3 fallback / §8.6 contract)
# --------------------------------------------------------------------------- #
class ProviderUnavailableError(RuntimeError):
    """Transport/timeout/5xx failure — eligible for binding fallback."""


class ModelBindingError(ProviderUnavailableError):
    """The org's configured model cannot be used (deleted, disabled or unreadable key).

    The message is written for people (it names the purpose and what to fix) and never
    carries key material, so the API may show it as is.
    """


class ProviderContractError(RuntimeError):
    """The provider answered, but not according to the role's contract."""


class DecisionContractError(ProviderContractError):
    """Decision model returned malformed/unvalidated output (never auto-route)."""


class EmbeddingContractError(ProviderContractError):
    """Embedding response has the wrong model id or vector dimensions."""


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
    # Plan §8.6: native Decisions API -> True; JSON-mode chat model -> False;
    # fake -> True. Uncalibrated results are capped at the `review` band unless
    # the org opts into `allow_uncalibrated_auto_route`.
    calibrated: bool = True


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
