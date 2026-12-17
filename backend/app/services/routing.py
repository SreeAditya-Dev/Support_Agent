"""Routing service — the L2 layer of the model ladder.

One Decision call, 4–6 atomic questions, no generation. The taxonomy lives in
the DB per org; this module takes the descriptions as input so it stays
tenant-agnostic and unit-testable.

Fallback chain (PLAN.md §5.3 "API error/timeout"):
  1. DecisionProvider.decide()       — primary
  2. GenerationProvider.answer()     — structured JSON fallback
  3. Synthetic human-band result     — never 500

Thresholds (PLAN.md §5.3):
  - conf >= auto_route_confidence AND margin >= auto_route_margin  → band "auto"
  - review_route_confidence <= conf < auto_route_confidence        → band "review"
  - conf < review_route_confidence OR in_scope < min_in_scope OR margin < auto_route_margin
                                                                   → band "human"
Most conservative band wins when multiple conditions fire.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Literal

from app.core.config import get_settings
from app.domain.schemas import RouteRequest, RouteResponse
from app.providers.base import (
    DecisionAnswer,
    DecisionProvider,
    DecisionQuestion,
    GenerationProvider,
)
from app.providers.factory import decision_provider_for, generation_provider_for
from app.providers.resolver import ResolvedModel, call_with_fallback, resolve
from app.services.injection import InjectionFinding, mentioned_teams, sanitise_injection
from app.services.pii import redact_pii

logger = logging.getLogger(__name__)

DEFAULT_TEAMS: dict[str, str] = {
    "technical": "Bugs, errors, integrations, API, performance.",
    "billing": "Payments, invoices, refunds, subscriptions, pricing.",
    "account": "Login, password, profile, permissions, deletion.",
    "shipping_ops": "Delivery, tracking, returns, address changes.",
    "sales": "Pre-sales, demos, quotes, partnerships.",
    "other": "Anything outside the categories above.",
}

SEVERITY_LEVELS = ["Cosmetic", "Workaround available", "Fully blocked"]
CHURN_LEVELS = ["None", "Mild frustration", "Mentions alternatives", "Threatens to cancel"]

RoutingBand = Literal["auto", "review", "human"]


def build_questions(teams: dict[str, str] | None = None) -> list[DecisionQuestion]:
    """Build the question set for one Decision call.

    ``teams`` should be ``{name: description}`` for the org's active teams.
    If absent, falls back to ``DEFAULT_TEAMS``. An ``other`` catch-all is
    always injected so the model always has an escape hatch.
    """
    resolved = dict(teams) if teams else dict(DEFAULT_TEAMS)
    if "other" not in resolved:
        resolved["other"] = "Anything outside the categories above."
    return [
        DecisionQuestion(
            key="team",
            type="choice",
            instructions="Which team should handle this request?",
            criteria=resolved,
        ),
        DecisionQuestion(
            key="in_scope",
            type="noul",
            instructions=(
                "Is this a support request for this product, not spam or an unrelated message?"
            ),
            true_description="A real customer asking for help with this product.",
            false_description="Spam, marketing, or an unrelated message.",
        ),
        DecisionQuestion(
            key="severity",
            type="score",
            instructions="How blocked is the customer?",
            criteria=SEVERITY_LEVELS,
        ),
        DecisionQuestion(
            key="churn_risk",
            type="score",
            instructions="How likely is the customer to churn if unresolved?",
            criteria=CHURN_LEVELS,
        ),
    ]


def _compute_margin(probabilities: dict[str, float]) -> float:
    """Return top-1 minus top-2 probability; 0.0 when fewer than 2 entries.

    Plan §8.6: a generic adapter that omits probabilities must not look
    maximally confident, so fewer than two entries yields 0.0 margin (forcing
    at least review) rather than 1.0 (which would look like auto-route).
    """
    if len(probabilities) < 2:
        return 0.0
    sorted_probs = sorted(probabilities.values(), reverse=True)
    return sorted_probs[0] - sorted_probs[1]


def _classify_band(
    *,
    confidence: float,
    margin: float,
    in_scope: float | None,
    auto_route_confidence: float,
    review_route_confidence: float,
    auto_route_margin: float,
    min_in_scope: float,
    calibrated: bool = True,
    allow_uncalibrated_auto_route: bool = False,
) -> RoutingBand:
    """Apply three-band policy (PLAN.md §5.3). Most conservative band wins.

    Plan §8.6: when ``calibrated is False`` (chat model in JSON mode), cap the
    result at ``review`` unless the org opts into
    ``settings.allow_uncalibrated_auto_route = true``.
    """
    band = _classify_band_uncapped(
        confidence=confidence,
        margin=margin,
        in_scope=in_scope,
        auto_route_confidence=auto_route_confidence,
        review_route_confidence=review_route_confidence,
        auto_route_margin=auto_route_margin,
        min_in_scope=min_in_scope,
    )
    if not calibrated and not allow_uncalibrated_auto_route and band == "auto":
        return "review"
    return band


def _classify_band_uncapped(
    *,
    confidence: float,
    margin: float,
    in_scope: float | None,
    auto_route_confidence: float,
    review_route_confidence: float,
    auto_route_margin: float,
    min_in_scope: float,
) -> RoutingBand:
    """Apply three-band policy without the calibration cap."""
    # human conditions (checked first so they always win)
    if in_scope is not None and in_scope < min_in_scope:
        return "human"
    if confidence < review_route_confidence:
        return "human"
    if margin < auto_route_margin:
        return "human"
    # auto condition (all criteria must pass)
    if confidence >= auto_route_confidence:
        return "auto"
    # review: in [review_route_confidence, auto_route_confidence)
    return "review"


async def _fallback_via_generation(
    *,
    generation_provider: GenerationProvider,
    text_parts: list[str],
    teams: dict[str, str],
    model_name: str,
    started: float,
) -> tuple[str, float, dict[str, object], str]:
    """Attempt structured routing via the generation provider.

    Returns ``(team, confidence, probabilities_dict, model_name)``.
    Raises on failure (caller handles).
    """
    allowed_keys = list(teams.keys())
    prompt_body = (
        "You are a support ticket router. "
        "Reply with ONLY valid JSON on a single line.\n"
        "Return: {\"team\": \"<one of the taxonomy keys>\", \"confidence\": <0.0-1.0>}\n"
        f"Taxonomy keys (choose exactly one): {allowed_keys}\n\n"
        "Ticket:\n" + "\n".join(text_parts)
    )
    gen_result = await generation_provider.answer(
        question=prompt_body,
        context_chunks=[],
    )
    raw = (gen_result.answer or gen_result.raw or "").strip()
    parsed = json.loads(raw)
    team = str(parsed.get("team", "other"))
    if team not in teams:
        team = "other"
    confidence = float(parsed.get("confidence", 0.5))
    probabilities_gen: dict[str, object] = {team: confidence, "fallback": 1.0}
    return team, confidence, probabilities_gen, model_name


_DecisionTuple = tuple[
    str, float, dict[str, object], float | None, float | None, float | None,
    str, int, float, str
]


async def _attempt_decision(
    *,
    decision_provider: DecisionProvider,
    text_parts: list[str],
    questions: list[DecisionQuestion],
) -> _DecisionTuple:
    """Run the Decision provider and extract routing fields.

    Returns:
        team, confidence, probabilities, in_scope, severity, churn_risk,
        model, latency_ms, cost_usd, fallback_stage
    """
    result = await decision_provider.decide(text_parts=text_parts, questions=questions)
    team_ans: DecisionAnswer = result.answers["team"]
    in_scope_ans: DecisionAnswer = result.answers["in_scope"]
    severity_ans: DecisionAnswer = result.answers.get("severity", DecisionAnswer(
        key="severity", type="score", confidence=0.0
    ))
    churn_ans: DecisionAnswer = result.answers.get("churn_risk", DecisionAnswer(
        key="churn_risk", type="score", confidence=0.0
    ))
    probs_obj: dict[str, object] = dict(team_ans.probabilities)
    return (
        team_ans.choice or "other",
        team_ans.confidence,
        probs_obj,
        in_scope_ans.probability,
        severity_ans.score,
        churn_ans.score,
        result.model,
        result.latency_ms,
        result.cost_usd,
        "decision",
    )


async def route_ticket(
    request: RouteRequest,
    *,
    teams: dict[str, str] | None = None,
    db=None,
    org_id=None,
    _decision_provider: DecisionProvider | None = None,
    _generation_provider: GenerationProvider | None = None,
) -> RouteResponse:
    """Route one ticket.

    ``teams`` — org taxonomy ``{name: description}``; falls back to
    ``DEFAULT_TEAMS`` when ``None``. Injectable providers enable unit tests
    without touching the registry / settings.

    ``db`` / ``org_id`` — when provided, resolution goes through the plan §8.3
    resolver (DB binding → env → fake) with binding fallback. When omitted,
    falls back to the legacy registry providers for backward compatibility.
    """
    settings = get_settings()

    # Resolve providers (allow injection for testing)
    if _decision_provider is None:
        if db is not None and org_id is not None:
            from app.providers.resolver import reset_resolver_cache

            reset_resolver_cache()
            resolved = await resolve(db, org_id, "decision")
            _decision_provider = decision_provider_for(resolved)
            decision_calibrated = resolved.calibrated
        else:
            from app.providers.registry import get_decision_provider

            _decision_provider = get_decision_provider()
            decision_calibrated = True
    else:
        decision_calibrated = True

    if _generation_provider is None:
        if db is not None and org_id is not None:
            resolved_gen = await resolve(db, org_id, "generation")
            _generation_provider = generation_provider_for(resolved_gen)
            generation_model = resolved_gen.model_id
        else:
            from app.providers.registry import get_generation_provider

            _generation_provider = get_generation_provider()
            generation_model = settings.anthropic_model
    else:
        generation_model = "injected"

    effective_teams = dict(teams) if teams else dict(DEFAULT_TEAMS)
    if "other" not in effective_teams:
        effective_teams["other"] = "Anything outside the categories above."

    questions = build_questions(effective_teams)

    text_parts = [f"Subject: {request.subject}", request.body]
    if request.customer_tier:
        text_parts.append(f"Customer tier: {request.customer_tier}")
    if request.product:
        text_parts.append(f"Product: {request.product}")

    # Strip prompt-injection spans before every model call (PLAN.md §12).
    injection_suspected = False
    injection_findings: list[InjectionFinding] = []
    if settings.injection_detection_enabled:
        sanitised_parts: list[str] = []
        for part in text_parts:
            clean_part, findings = sanitise_injection(part)
            sanitised_parts.append(clean_part)
            injection_findings.extend(findings)
        text_parts = sanitised_parts
        injection_suspected = bool(injection_findings)
        if injection_suspected:
            logger.info(
                "routing: removed %d prompt-injection spans before decision call",
                len(injection_findings),
            )

    # Redact PII before every model call (PLAN.md §12).
    if get_settings().pii_redaction_enabled:
        redacted_parts: list[str] = []
        pii_count = 0
        for part in text_parts:
            redacted_part, records = redact_pii(part)
            redacted_parts.append(redacted_part)
            pii_count += len(records)
        text_parts = redacted_parts
        if pii_count:
            logger.info(
                "routing: redacted %d PII entities before decision call", pii_count
            )

    # --- Stage 1: Decision provider (with binding fallback) ---
    team = "other"
    confidence = 0.0
    probabilities: dict[str, object] = {}
    in_scope: float | None = None
    severity: float | None = None
    churn_risk: float | None = None
    model = "fallback:none"
    latency_ms = 0
    cost_usd = 0.0
    fallback_stage = "decision"
    fallback_from: str | None = None
    t0 = time.perf_counter()

    try:
        if db is not None and org_id is not None:
            # Resolver path: try primary, fall back to binding fallback on ProviderUnavailable
            resolved = await resolve(db, org_id, "decision")

            async def _call(resolved_model: ResolvedModel):
                p = decision_provider_for(resolved_model)
                return await p.decide(text_parts=text_parts, questions=questions)

            result, model_that_ran, metadata = await call_with_fallback(resolved, _call)
            fallback_from = metadata.get("fallback_from")
            model = model_that_ran.model_id
            latency_ms = result.latency_ms
            cost_usd = result.cost_usd

            team_ans: DecisionAnswer = result.answers["team"]
            in_scope_ans: DecisionAnswer = result.answers["in_scope"]
            severity_ans: DecisionAnswer = result.answers.get("severity", DecisionAnswer(
                key="severity", type="score", confidence=0.0
            ))
            churn_ans: DecisionAnswer = result.answers.get("churn_risk", DecisionAnswer(
                key="churn_risk", type="score", confidence=0.0
            ))
            probs_obj: dict[str, object] = dict(team_ans.probabilities)
            team = team_ans.choice or "other"
            confidence = team_ans.confidence
            probabilities = probs_obj
            in_scope = in_scope_ans.probability
            severity = severity_ans.score
            churn_risk = churn_ans.score
            model = result.model
            latency_ms = result.latency_ms
            cost_usd = result.cost_usd
            fallback_stage = "decision"
        else:
            (
                team,
                confidence,
                probabilities,
                in_scope,
                severity,
                churn_risk,
                model,
                latency_ms,
                cost_usd,
                fallback_stage,
            ) = await _attempt_decision(
                decision_provider=_decision_provider,
                text_parts=text_parts,
                questions=questions,
            )
    except Exception as exc:
        logger.warning("Decision provider failed (%s), trying generation fallback", exc)
        # --- Stage 2: Generation provider fallback ---
        try:
            gen_team, gen_conf, gen_probs_obj, gen_model = await _fallback_via_generation(
                generation_provider=_generation_provider,
                text_parts=text_parts,
                teams=effective_teams,
                model_name=generation_model,
                started=t0,
            )
            team = gen_team
            confidence = gen_conf
            probabilities = gen_probs_obj
            in_scope = None  # generation fallback doesn't assess scope
            model = gen_model
            latency_ms = int((time.perf_counter() - t0) * 1000)
            fallback_stage = "generation"
        except Exception as exc2:
            logger.error("Generation fallback also failed (%s), returning synthetic human", exc2)
            # --- Stage 3: Synthetic human result ---
            team = "other"
            confidence = 0.0
            synth: dict[str, object] = {"other": 1.0}
            probabilities = synth
            in_scope = None
            model = "fallback:none"
            latency_ms = int((time.perf_counter() - t0) * 1000)
            fallback_stage = "none"

    # Annotate probabilities with fallback stage info
    if fallback_stage != "decision":
        probabilities["fallback"] = 1.0
        probabilities["fallback_stage"] = fallback_stage
        if fallback_from:
            probabilities["fallback_from"] = fallback_from

    margin = _compute_margin(
        {
            k: v
            for k, v in probabilities.items()
            if k not in ("fallback", "fallback_stage", "fallback_from")
            and isinstance(v, (int, float))
        }
    )

    # Discount an attacker-named team: if the prediction merely echoes a
    # team the removed injection spans tried to force (e.g. the keyword
    # survives only in the subject), fall back to the catch-all. The
    # probability evidence is left untouched for the human reviewer.
    if injection_suspected:
        attacked_teams = mentioned_teams(injection_findings, effective_teams.keys())
        if team != "other" and team in attacked_teams:
            other_prob = probabilities.get("other")
            logger.info(
                "routing: prediction %s echoes injected team, discounting to other",
                team,
            )
            team = "other"
            confidence = (
                float(other_prob)
                if isinstance(other_prob, (int, float))
                and not isinstance(other_prob, bool)
                else 0.0
            )

    # Read org settings for allow_uncalibrated_auto_route if db/org_id available
    allow_uncalibrated = False
    if db is not None and org_id is not None:
        from sqlalchemy import select

        from app.domain.models import Organization

        org_result = await db.execute(
            select(Organization.settings).where(Organization.id == org_id)
        )
        org_settings = org_result.scalar_one_or_none() or {}
        allow_uncalibrated = bool(org_settings.get("allow_uncalibrated_auto_route", False))

    band = _classify_band(
        confidence=confidence,
        margin=margin,
        in_scope=in_scope,
        auto_route_confidence=settings.auto_route_confidence,
        review_route_confidence=settings.review_route_confidence,
        auto_route_margin=settings.auto_route_margin,
        min_in_scope=settings.min_in_scope,
        calibrated=decision_calibrated,
        allow_uncalibrated_auto_route=allow_uncalibrated,
    )

    # Always force human band for synthetic/generation fallback with zero confidence
    if fallback_stage == "none":
        band = "human"

    # Injection-suspected tickets never auto-route: at least review, so a
    # human sees every override attempt (most conservative band still wins).
    if injection_suspected and band == "auto":
        band = "review"

    return RouteResponse(
        team=team,
        confidence=confidence,
        needs_review=(band != "auto"),
        injection_suspected=injection_suspected,
        decision=band,
        margin=margin,
        severity=severity,
        churn_risk=churn_risk,
        in_scope=in_scope,
        probabilities=probabilities,
        fallback_stage=fallback_stage,
        model=model,
        latency_ms=latency_ms,
        cost_usd=cost_usd,
    )
