"""Offline unit tests for the Week 3 routing policy (no DB, no network).

Covers:
- Three-band boundary conditions (0.70/0.69/0.50/0.49)
- Margin gating (< 0.15 → human)
- in_scope < 0.80 → human band
- Taxonomy 'other' catch-all injection
- DB-taxonomy precedence over DEFAULT_TEAMS
- All three fallback stages (decision ok / generation fallback / synthetic human)
"""

from __future__ import annotations

import pytest

from app.domain.schemas import RouteRequest, RouteResponse
from app.providers.base import (
    DecisionAnswer,
    DecisionQuestion,
    DecisionResult,
    GenerationResult,
)
from app.services.routing import (
    DEFAULT_TEAMS,
    _classify_band,
    _compute_margin,
    build_questions,
    route_ticket,
)


# --------------------------------------------------------------------------- #
# helpers / stub providers
# --------------------------------------------------------------------------- #
def _make_decision_result(
    *,
    team: str = "billing",
    confidence: float = 0.80,
    probabilities: dict[str, float] | None = None,
    in_scope: float = 0.95,
    severity: float = 1.2,
    churn_risk: float = 0.6,
    model: str = "stub-decision",
    latency_ms: int = 5,
    cost_usd: float = 0.0,
) -> DecisionResult:
    probs = probabilities or {team: confidence, "other": 1.0 - confidence}
    return DecisionResult(
        answers={
            "team": DecisionAnswer(
                key="team",
                type="choice",
                confidence=confidence,
                choice=team,
                probabilities=probs,
            ),
            "in_scope": DecisionAnswer(
                key="in_scope",
                type="noul",
                confidence=abs(in_scope - 0.5) * 2,
                probability=in_scope,
            ),
            "severity": DecisionAnswer(
                key="severity",
                type="score",
                confidence=0.75,
                score=severity,
            ),
            "churn_risk": DecisionAnswer(
                key="churn_risk",
                type="score",
                confidence=0.75,
                score=churn_risk,
            ),
        },
        model=model,
        latency_ms=latency_ms,
        input_tokens=10,
        cost_usd=cost_usd,
    )


class StubDecisionProvider:
    """Returns a canned DecisionResult."""

    def __init__(self, result: DecisionResult) -> None:
        self._result = result

    async def decide(
        self,
        *,
        text_parts: list[str],
        questions: list[DecisionQuestion],
    ) -> DecisionResult:
        return self._result


class FailingDecisionProvider:
    """Always raises, forcing the generation fallback."""

    async def decide(
        self,
        *,
        text_parts: list[str],
        questions: list[DecisionQuestion],
    ) -> DecisionResult:
        raise RuntimeError("decision provider down")


class StubGenerationProvider:
    """Returns structured JSON routing output."""

    def __init__(self, team: str = "billing", confidence: float = 0.60) -> None:
        self._team = team
        self._confidence = confidence

    async def answer(
        self,
        *,
        question: str,
        context_chunks: list[tuple[str, str]],
    ) -> GenerationResult:
        import json

        raw = json.dumps({"team": self._team, "confidence": self._confidence})
        return GenerationResult(
            answer=raw,
            citations=[],
            confidence=self._confidence,
            needs_human=False,
            model="stub-generation",
            input_tokens=5,
            output_tokens=5,
            latency_ms=10,
            cost_usd=0.0,
            raw=raw,
        )


class FailingGenerationProvider:
    """Always raises, forcing the synthetic human fallback."""

    async def answer(
        self,
        *,
        question: str,
        context_chunks: list[tuple[str, str]],
    ) -> GenerationResult:
        raise RuntimeError("generation provider also down")


# --------------------------------------------------------------------------- #
# _compute_margin
# --------------------------------------------------------------------------- #
def test_margin_two_entries() -> None:
    probs = {"billing": 0.75, "other": 0.25}
    assert abs(_compute_margin(probs) - 0.50) < 1e-9


def test_margin_single_entry_is_zero() -> None:
    assert _compute_margin({"billing": 0.90}) == 0.0


def test_margin_empty_is_zero() -> None:
    assert _compute_margin({}) == 0.0


def test_margin_many_entries() -> None:
    probs = {"billing": 0.50, "technical": 0.30, "account": 0.20}
    assert abs(_compute_margin(probs) - 0.20) < 1e-9


# --------------------------------------------------------------------------- #
# _classify_band thresholds
# --------------------------------------------------------------------------- #
_BAND_DEFAULTS = dict(
    auto_route_confidence=0.70,
    review_route_confidence=0.50,
    auto_route_margin=0.15,
    min_in_scope=0.80,
)


def test_band_auto_at_exactly_070() -> None:
    assert (
        _classify_band(confidence=0.70, margin=0.20, in_scope=0.95, **_BAND_DEFAULTS) == "auto"
    )


def test_band_review_at_069() -> None:
    assert (
        _classify_band(confidence=0.69, margin=0.20, in_scope=0.95, **_BAND_DEFAULTS) == "review"
    )


def test_band_review_at_050() -> None:
    assert (
        _classify_band(confidence=0.50, margin=0.20, in_scope=0.95, **_BAND_DEFAULTS) == "review"
    )


def test_band_human_at_049() -> None:
    assert (
        _classify_band(confidence=0.49, margin=0.20, in_scope=0.95, **_BAND_DEFAULTS) == "human"
    )


def test_band_human_margin_below_015() -> None:
    # Confidence passes auto threshold but margin is too thin → human
    assert (
        _classify_band(confidence=0.80, margin=0.14, in_scope=0.95, **_BAND_DEFAULTS) == "human"
    )


def test_band_human_margin_exactly_015_passes() -> None:
    # margin == auto_route_margin should NOT force human (boundary is exclusive)
    # 0.70 conf + 0.15 margin → auto
    assert (
        _classify_band(confidence=0.70, margin=0.15, in_scope=0.95, **_BAND_DEFAULTS) == "auto"
    )


def test_band_human_in_scope_below_080() -> None:
    # in_scope < 0.80 always human, regardless of confidence and margin
    assert (
        _classify_band(confidence=0.90, margin=0.50, in_scope=0.79, **_BAND_DEFAULTS) == "human"
    )


def test_band_human_in_scope_none_no_penalty() -> None:
    # None in_scope (generation fallback) should not force human
    band = _classify_band(confidence=0.70, margin=0.20, in_scope=None, **_BAND_DEFAULTS)
    assert band == "auto"


def test_band_all_human_conditions_fire() -> None:
    # conf < 0.50, margin < 0.15, in_scope < 0.80 → still human
    assert (
        _classify_band(confidence=0.30, margin=0.05, in_scope=0.60, **_BAND_DEFAULTS) == "human"
    )


# --------------------------------------------------------------------------- #
# build_questions — catch-all injection
# --------------------------------------------------------------------------- #
def test_build_questions_default_has_other() -> None:
    qs = build_questions()
    team_q = next(q for q in qs if q.key == "team")
    assert isinstance(team_q.criteria, dict)
    assert "other" in team_q.criteria


def test_build_questions_other_injected_when_missing() -> None:
    custom = {"technical": "Bugs.", "billing": "Invoices."}
    qs = build_questions(custom)
    team_q = next(q for q in qs if q.key == "team")
    assert isinstance(team_q.criteria, dict)
    assert "other" in team_q.criteria


def test_build_questions_other_not_duplicated_when_present() -> None:
    custom = {"technical": "Bugs.", "other": "Everything else."}
    qs = build_questions(custom)
    team_q = next(q for q in qs if q.key == "team")
    assert isinstance(team_q.criteria, dict)
    assert list(team_q.criteria).count("other") == 1


def test_build_questions_uses_custom_taxonomy() -> None:
    custom = {"red": "Red team.", "blue": "Blue team."}
    qs = build_questions(custom)
    team_q = next(q for q in qs if q.key == "team")
    assert isinstance(team_q.criteria, dict)
    assert "red" in team_q.criteria
    assert "blue" in team_q.criteria
    # DEFAULT_TEAMS keys should NOT appear
    assert "billing" not in team_q.criteria


def test_build_questions_fallback_to_defaults_when_none() -> None:
    qs = build_questions(None)
    team_q = next(q for q in qs if q.key == "team")
    assert isinstance(team_q.criteria, dict)
    for key in DEFAULT_TEAMS:
        assert key in team_q.criteria


# --------------------------------------------------------------------------- #
# route_ticket — band boundary integration
# --------------------------------------------------------------------------- #
REQUEST = RouteRequest(subject="Invoice double charge", body="I see two charges on my invoice")


@pytest.mark.asyncio
async def test_auto_band_at_confidence_070_margin_020() -> None:
    result = await route_ticket(
        REQUEST,
        _decision_provider=StubDecisionProvider(
            _make_decision_result(
                team="billing",
                confidence=0.70,
                probabilities={"billing": 0.70, "other": 0.30},  # margin 0.40
            )
        ),
        _generation_provider=StubGenerationProvider(),
    )
    assert result.decision == "auto"
    assert result.needs_review is False
    assert result.team == "billing"


@pytest.mark.asyncio
async def test_review_band_at_confidence_069() -> None:
    result = await route_ticket(
        REQUEST,
        _decision_provider=StubDecisionProvider(
            _make_decision_result(
                team="billing",
                confidence=0.69,
                probabilities={"billing": 0.69, "other": 0.31},  # margin 0.38
            )
        ),
        _generation_provider=StubGenerationProvider(),
    )
    assert result.decision == "review"
    assert result.needs_review is True


@pytest.mark.asyncio
async def test_review_band_at_confidence_050() -> None:
    result = await route_ticket(
        REQUEST,
        _decision_provider=StubDecisionProvider(
            _make_decision_result(
                team="billing",
                confidence=0.50,
                probabilities={"billing": 0.50, "other": 0.50},
            )
        ),
        _generation_provider=StubGenerationProvider(),
    )
    # margin = 0.0 < 0.15 → human, not review
    assert result.decision == "human"


@pytest.mark.asyncio
async def test_human_band_at_confidence_049() -> None:
    result = await route_ticket(
        REQUEST,
        _decision_provider=StubDecisionProvider(
            _make_decision_result(
                team="billing",
                confidence=0.49,
                probabilities={"billing": 0.49, "other": 0.51},
            )
        ),
        _generation_provider=StubGenerationProvider(),
    )
    assert result.decision == "human"
    assert result.needs_review is True


@pytest.mark.asyncio
async def test_human_band_thin_margin() -> None:
    # Confidence passes auto (0.80) but margin is below 0.15
    result = await route_ticket(
        REQUEST,
        _decision_provider=StubDecisionProvider(
            _make_decision_result(
                team="billing",
                confidence=0.80,
                probabilities={"billing": 0.52, "technical": 0.48},  # margin 0.04
            )
        ),
        _generation_provider=StubGenerationProvider(),
    )
    assert result.decision == "human"
    assert result.margin < 0.15


@pytest.mark.asyncio
async def test_human_band_low_in_scope() -> None:
    result = await route_ticket(
        REQUEST,
        _decision_provider=StubDecisionProvider(
            _make_decision_result(
                team="billing",
                confidence=0.90,
                probabilities={"billing": 0.90, "other": 0.10},
                in_scope=0.70,  # below 0.80 threshold
            )
        ),
        _generation_provider=StubGenerationProvider(),
    )
    assert result.decision == "human"


# --------------------------------------------------------------------------- #
# route_ticket — taxonomy precedence
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_db_taxonomy_overrides_defaults() -> None:
    custom = {"red_team": "Red issues.", "blue_team": "Blue issues."}
    qs = build_questions(custom)
    team_q = next(q for q in qs if q.key == "team")
    # DB taxonomy must NOT include DEFAULT_TEAMS keys
    assert isinstance(team_q.criteria, dict)
    assert "billing" not in team_q.criteria
    assert "red_team" in team_q.criteria
    assert "blue_team" in team_q.criteria
    assert "other" in team_q.criteria  # always injected


@pytest.mark.asyncio
async def test_route_ticket_passes_teams_to_provider() -> None:
    custom = {"red": "Red.", "blue": "Blue.", "other": "Other."}

    class _CapturingProvider:
        captured: list[DecisionQuestion] = []

        async def decide(
            self,
            *,
            text_parts: list[str],
            questions: list[DecisionQuestion],
        ) -> DecisionResult:
            self.captured = questions
            return _make_decision_result(team="red", confidence=0.75,
                                         probabilities={"red": 0.75, "blue": 0.15, "other": 0.10})

    cap = _CapturingProvider()
    await route_ticket(REQUEST, teams=custom, _decision_provider=cap,
                       _generation_provider=StubGenerationProvider())
    team_q = next(q for q in cap.captured if q.key == "team")
    assert isinstance(team_q.criteria, dict)
    assert "red" in team_q.criteria
    assert "billing" not in team_q.criteria


# --------------------------------------------------------------------------- #
# route_ticket — fallback chain
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_stage1_decision_ok() -> None:
    """Normal path: decision provider succeeds."""
    result = await route_ticket(
        REQUEST,
        _decision_provider=StubDecisionProvider(
            _make_decision_result(
                team="billing",
                confidence=0.75,
                probabilities={"billing": 0.75, "other": 0.25},
            )
        ),
        _generation_provider=StubGenerationProvider(),
    )
    assert result.fallback_stage == "decision"
    assert result.team == "billing"
    assert result.decision in ("auto", "review", "human")


@pytest.mark.asyncio
async def test_stage2_generation_fallback() -> None:
    """Decision fails → generation fallback is used."""
    result = await route_ticket(
        REQUEST,
        _decision_provider=FailingDecisionProvider(),
        _generation_provider=StubGenerationProvider(team="billing", confidence=0.60),
    )
    assert result.fallback_stage == "generation"
    assert result.team == "billing"
    # Generation fallback with conf=0.60 and no margin < 0.15 → human or review
    assert result.decision in ("review", "human")
    # probabilities should contain fallback marker
    assert result.probabilities.get("fallback") == 1.0


@pytest.mark.asyncio
async def test_stage3_synthetic_human_fallback() -> None:
    """Both decision and generation fail → synthetic human result."""
    result = await route_ticket(
        REQUEST,
        _decision_provider=FailingDecisionProvider(),
        _generation_provider=FailingGenerationProvider(),
    )
    assert result.fallback_stage == "none"
    assert result.team == "other"
    assert result.confidence == 0.0
    assert result.decision == "human"
    assert result.needs_review is True
    assert result.model == "fallback:none"


@pytest.mark.asyncio
async def test_generation_fallback_unknown_team_maps_to_other() -> None:
    """Generation returns a team key not in taxonomy → 'other'."""

    class _UnknownTeamGen:
        async def answer(
            self,
            *,
            question: str,
            context_chunks: list[tuple[str, str]],
        ) -> GenerationResult:
            import json

            raw = json.dumps({"team": "NONEXISTENT_TEAM_XYZ", "confidence": 0.65})
            return GenerationResult(
                answer=raw,
                citations=[],
                confidence=0.65,
                needs_human=False,
                model="stub-gen",
                input_tokens=5,
                output_tokens=5,
                latency_ms=5,
                cost_usd=0.0,
                raw=raw,
            )

    result = await route_ticket(
        REQUEST,
        _decision_provider=FailingDecisionProvider(),
        _generation_provider=_UnknownTeamGen(),
    )
    assert result.team == "other"
    assert result.fallback_stage == "generation"


# --------------------------------------------------------------------------- #
# response shape
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_response_has_all_fields() -> None:
    result = await route_ticket(REQUEST)
    # All fields must be present
    assert hasattr(result, "team")
    assert hasattr(result, "confidence")
    assert hasattr(result, "needs_review")
    assert hasattr(result, "decision")
    assert hasattr(result, "margin")
    assert hasattr(result, "probabilities")
    assert hasattr(result, "fallback_stage")
    assert hasattr(result, "model")
    assert hasattr(result, "latency_ms")
    assert hasattr(result, "cost_usd")


@pytest.mark.asyncio
async def test_needs_review_is_band_not_auto() -> None:
    """needs_review must equal (decision != 'auto') for all bands."""
    for conf, margin_probs, expected_band in [
        (0.80, {"billing": 0.80, "other": 0.20}, "auto"),
        (0.65, {"billing": 0.65, "other": 0.35}, "review"),
        (0.40, {"billing": 0.40, "other": 0.60}, "human"),
    ]:
        result = await route_ticket(
            REQUEST,
            _decision_provider=StubDecisionProvider(
                _make_decision_result(
                    team="billing",
                    confidence=conf,
                    probabilities=margin_probs,
                    in_scope=0.95,
                )
            ),
            _generation_provider=StubGenerationProvider(),
        )
        assert result.needs_review == (result.decision != "auto"), (
            f"conf={conf}: needs_review={result.needs_review} but decision={result.decision}"
        )
