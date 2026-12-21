"""Prompt and parsing shared by every adapter that emulates a Decision call with a chat model.

A native Decisions endpoint returns calibrated probabilities. A general chat model in JSON
mode (OpenAI-compatible chat, Gemini ``generateContent``) only *reports* probabilities, so
those adapters share this module and mark their result ``calibrated=False`` (plan §8.6).

Rubric convention for ``score`` questions: ``criteria`` is an ordered list of levels and the
answer is a 0-based index into it (``0`` = first level), which is what routing consumes.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.providers.base import DecisionAnswer, DecisionQuestion


def choice_options(question: DecisionQuestion) -> list[str]:
    """The allowed values of a ``choice`` question (a dict's keys, a list as is)."""
    return [str(option) for option in (question.criteria or [])]


def decision_prompt(text: str, questions: list[DecisionQuestion]) -> str:
    lines = [
        "Analyze the following text and answer every question in structured JSON.",
        "",
        f"TEXT:\n{text}",
        "",
        "QUESTIONS:",
    ]
    for question in questions:
        lines += ["", f"{question.key}:", f"  {question.instructions}"]
        criteria = question.criteria
        if question.type == "score" and isinstance(criteria, list):
            levels = "; ".join(f"{i} = {level}" for i, level in enumerate(criteria))
            lines.append(f"  Answer with a number from 0 to {len(criteria) - 1}. Levels: {levels}")
        elif isinstance(criteria, Mapping):
            lines.append("  Options:")
            lines += [f"    - {name}: {description}" for name, description in criteria.items()]
        elif criteria:
            lines.append(f"  Options: {', '.join(str(option) for option in criteria)}")
        if question.true_description:
            lines.append(f"  Yes means: {question.true_description}")
        if question.false_description:
            lines.append(f"  No means: {question.false_description}")
    lines += [
        "",
        "For choice questions give a probability for every option, summing to 1. "
        "Give each answer a confidence between 0 and 1.",
    ]
    return "\n".join(lines)


def _clamp(value: Any, low: float = 0.0, high: float = 1.0) -> float:
    try:
        return min(max(float(value), low), high)
    except (TypeError, ValueError):
        return low


def _number(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def normalize_probabilities(raw: Mapping[str, Any], options: list[str]) -> dict[str, float]:
    """Keep the allowed options, drop negatives, rescale to sum to 1.

    A model that reports 0.7/0.5 has told us the ranking but not a distribution; routing's
    margin and the contract test both need one.
    """
    probabilities = {option: max(_clamp(raw.get(option, 0.0), 0.0, 1e9), 0.0) for option in options}
    total = sum(probabilities.values())
    if total <= 0:
        return {}
    return {option: value / total for option, value in probabilities.items()}


def answers_from_json(
    parsed: Mapping[str, Any], questions: list[DecisionQuestion]
) -> dict[str, DecisionAnswer]:
    """Turn the model's JSON object into ``DecisionAnswer`` objects; unanswered keys are omitted."""
    answers: dict[str, DecisionAnswer] = {}
    for question in questions:
        item = parsed.get(question.key)
        if not isinstance(item, Mapping):
            continue
        probabilities: dict[str, float] = {}
        choice = item.get("choice")
        if question.type == "choice":
            probabilities = normalize_probabilities(
                item.get("probabilities") or {}, choice_options(question)
            )
            if choice not in probabilities and probabilities:
                choice = max(probabilities, key=lambda option: probabilities[option])
        answers[question.key] = DecisionAnswer(
            key=question.key,
            type=question.type,
            confidence=_clamp(item.get("confidence", 0.0)),
            choice=choice if isinstance(choice, str) else None,
            # Decisions API names yes/no probability ``noul``; generateContent uses ``probability``.
            probability=(
                _clamp(p) if (p := item.get("probability", item.get("noul"))) is not None else None
            ),
            score=_number(item.get("score")),
            probabilities=probabilities,
        )
    return answers
