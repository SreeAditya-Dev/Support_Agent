"""Gemini decisions: real wire format, calibration by model, and no key in any error text.

The screenshot that motivated this: the Decision contract test showed
``Client error '404 Not Found' for url '.../gemini-decision-1:decide?key=AQ.Ab8...'`` -- a
nonexistent endpoint, and the API key in the message. Offline: ``httpx.MockTransport``.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from app.core.crypto import REDACTED, scrub_secrets
from app.domain.models import ProviderCredential
from app.providers.base import DecisionContractError, DecisionQuestion, ProviderUnavailableError
from app.providers.decision_json import answers_from_json, decision_prompt
from app.providers.gemini_decision import GeminiDecisionProvider, is_native_decision_model
from app.providers.resolver import ResolvedModel, _is_calibrated
from app.services import provider_config
from app.services.provider_config import ProviderConfigService, _discover_google
from app.services.routing import DEFAULT_TEAMS, build_questions

KEY = "AQ.Ab8-fake-test-key-do-not-leak"
BASE = "https://generativelanguage.googleapis.com/v1beta"
QUESTIONS = build_questions(DEFAULT_TEAMS)


def _generate_response(team_probs: dict[str, float], **extra: object) -> dict:
    answer = {
        "team": {"choice": "billing", "confidence": 0.9, "probabilities": team_probs},
        "in_scope": {"probability": 0.97, "confidence": 0.9},
        "severity": {"score": 1, "confidence": 0.7},
        "churn_risk": {"score": 0, "confidence": 0.6},
    }
    return {
        "candidates": [{"content": {"parts": [{"text": json.dumps(answer)}]}}],
        "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 40, **extra},
    }


def _provider(handler, model: str = "gemini-3.5-flash-lite") -> GeminiDecisionProvider:  # type: ignore[no-untyped-def]
    return GeminiDecisionProvider(
        base_url=BASE, api_key=KEY, model_id=model, transport=httpx.MockTransport(handler)
    )


EVEN = {name: 1 / len(DEFAULT_TEAMS) for name in [*DEFAULT_TEAMS, "other"][: len(DEFAULT_TEAMS)]}


# --------------------------------------------------------------------------- #
# request shape and where the key goes
# --------------------------------------------------------------------------- #

async def test_the_key_is_a_header_never_in_the_url() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["header"] = request.headers.get("x-goog-api-key")
        seen["body"] = request.read().decode()
        return httpx.Response(200, json=_generate_response({"billing": 1.0}))

    await _provider(handler).decide(text_parts=["refund me"], questions=QUESTIONS)

    assert seen["header"] == KEY
    assert KEY not in str(seen["url"]) and "key=" not in str(seen["url"])
    assert KEY not in str(seen["body"])
    assert str(seen["url"]).endswith("/models/gemini-3.5-flash-lite:generateContent")


async def test_a_regular_model_uses_json_mode_with_a_spelled_out_schema() -> None:
    sent: dict[str, dict] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent["body"] = json.loads(request.read())
        return httpx.Response(200, json=_generate_response({"billing": 1.0}))

    await _provider(handler).decide(text_parts=["refund me"], questions=QUESTIONS)

    config = sent["body"]["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    team = config["responseSchema"]["properties"]["team"]["properties"]
    # Gemini's schema subset has no additionalProperties: every option is its own property.
    assert set(team["probabilities"]["properties"]) == set(DEFAULT_TEAMS) | {"other"}
    assert team["choice"]["enum"] == list(team["probabilities"]["properties"])
    assert "additionalProperties" not in json.dumps(config["responseSchema"])
    assert "refund me" in sent["body"]["contents"][0]["parts"][0]["text"]


async def test_the_native_decision_model_uses_the_decide_endpoint() -> None:
    urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "answers": {
                    "team": {"choice": "billing", "confidence": 0.9, "probabilities": {"billing": 1}}
                },
                "usage_metadata": {"prompt_token_count": 50},
            },
        )

    result = await _provider(handler, model="gemini-decision-1").decide(
        text_parts=["x"], questions=QUESTIONS
    )

    assert urls == [f"{BASE}/decisions"]
    assert result.calibrated is True


async def test_decision_2_yes_no_answers_are_read_from_noul() -> None:
    # Decisions API docs: yes/no answers come back as {"type": "noul", "noul": p, "confidence": c}.
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "answers": {"in_scope": {"type": "noul", "noul": 0.997, "confidence": 0.997}},
                "usage_metadata": {"prompt_token_count": 50},
            },
        )

    result = await _provider(handler, model="gemini-decision-2").decide(
        text_parts=["x"], questions=QUESTIONS
    )

    assert result.answers["in_scope"].probability == 0.997


def test_yes_no_meanings_go_inside_criteria_for_the_decisions_api() -> None:
    # Live 400 "Unknown parameter 'true_description'" when they were top-level fields.
    provider = GeminiDecisionProvider(base_url=BASE, api_key=KEY, model_id="gemini-decision-2")
    question = DecisionQuestion(
        key="in_scope", type="noul", instructions="Is this billing?",
        true_description="Payments.", false_description="Anything else.",
    )

    body = provider._native_body(["x"], [question])

    assert body["questions"]["in_scope"] == {
        "type": "noul",
        "instructions": "Is this billing?",
        "criteria": {"true_description": "Payments.", "false_description": "Anything else."},
    }


# --------------------------------------------------------------------------- #
# results
# --------------------------------------------------------------------------- #

async def test_reported_probabilities_are_normalised_and_the_result_is_uncalibrated() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        # 0.7 + 0.5 = 1.2: a ranking, not a distribution.
        return httpx.Response(200, json=_generate_response({"billing": 0.7, "account": 0.5}))

    result = await _provider(handler).decide(text_parts=["x"], questions=QUESTIONS)

    team = result.answers["team"]
    assert sum(team.probabilities.values()) == pytest.approx(1.0)
    assert team.probabilities["billing"] == pytest.approx(0.7 / 1.2)
    assert set(team.probabilities) == set(DEFAULT_TEAMS) | {"other"}  # every option present
    assert result.calibrated is False
    assert result.answers["in_scope"].probability == pytest.approx(0.97)
    assert result.answers["severity"].score == 1


async def test_thinking_tokens_are_billed_as_output() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_generate_response({"billing": 1.0}, thoughtsTokenCount=60))

    provider = GeminiDecisionProvider(
        base_url=BASE, api_key=KEY, model_id="m", transport=httpx.MockTransport(handler)
    )
    result = await provider.decide(text_parts=["x"], questions=QUESTIONS)
    assert result.input_tokens == 120  # output = 40 candidate + 60 thinking, priced with the model


async def test_unusable_output_is_a_contract_error_not_a_crash() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"candidates": [{"finishReason": "SAFETY", "content": {"parts": []}}]}
        )

    with pytest.raises(DecisionContractError, match="SAFETY"):
        await _provider(handler).decide(text_parts=["x"], questions=QUESTIONS)


# --------------------------------------------------------------------------- #
# errors never carry the URL or the key
# --------------------------------------------------------------------------- #

async def test_a_404_names_the_model_and_leaks_nothing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": {"message": "models/x is not found"}})

    with pytest.raises(ProviderUnavailableError) as caught:
        await _provider(handler, model="gemini-decision-1").decide(
            text_parts=["x"], questions=QUESTIONS
        )

    message = str(caught.value)
    assert "HTTP 404" in message and "gemini-decision-1" in message and "not available" in message
    assert KEY not in message and "key=" not in message and "googleapis.com" not in message


async def test_a_transport_failure_leaks_nothing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}", request=request)

    with pytest.raises(ProviderUnavailableError) as caught:
        await _provider(handler).decide(text_parts=["x"], questions=QUESTIONS)
    assert str(caught.value) == "Gemini request failed: ConnectError"


def test_scrub_secrets_masks_literals_query_values_and_bearer_tokens() -> None:
    text = (
        f"Client error '404' for url 'https://x/m:decide?key={KEY}&alt=json' "
        f"header Authorization: Bearer abcdefghijklmnop1234 literal {KEY}"
    )
    scrubbed = scrub_secrets(text, KEY)
    assert KEY not in scrubbed and "abcdefghijklmnop1234" not in scrubbed
    assert f"key={REDACTED}&alt=json" in scrubbed
    assert scrub_secrets("nothing to hide") == "nothing to hide"


async def test_the_contract_test_result_never_shows_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """The exact failure from the screenshot, through the real `_verify_decision`."""

    class Failing:
        async def decide(self, **_: object) -> None:
            raise httpx.HTTPStatusError(
                f"Client error '404 Not Found' for url '{BASE}/models/m:decide?key={KEY}'",
                request=httpx.Request("POST", BASE),
                response=httpx.Response(404),
            )

    monkeypatch.setattr(provider_config, "decision_provider_for", lambda resolved: Failing())
    resolved = ResolvedModel(
        kind="google", base_url=BASE, api_key=KEY, model_id="m", params={},
        credential_id=None, price=None, source="db",
    )

    result = await provider_config._verify_decision(resolved, DEFAULT_TEAMS)

    assert result.passed is False
    assert KEY not in (result.detail or "") and "key=AQ" not in (result.detail or "")
    assert REDACTED in (result.detail or "")


# --------------------------------------------------------------------------- #
# calibration follows the model, not the vendor
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    ("model", "native"),
    [("gemini-decision-1", True), ("Gemini-Decision-2", True), ("gemini-3.5-flash", False)],
)
def test_only_native_decision_models_are_calibrated(model: str, native: bool) -> None:
    assert is_native_decision_model(model) is native
    assert _is_calibrated("decision", "google", model) is native
    assert _is_calibrated("groundedness", "google", model) is native
    assert _is_calibrated("decision", "openai", model) is False
    assert _is_calibrated("generation", "google", model) is True


def test_the_old_two_argument_form_still_means_vendor_only() -> None:
    assert _is_calibrated("decision", "google") is True


def test_a_regular_gemini_binding_reads_as_uncalibrated() -> None:
    now = datetime.now(UTC)
    credential = ProviderCredential(
        id=uuid4(), org_id=uuid4(), kind="google", label="g", base_url=None,
        api_key_ciphertext=None, api_key_last4="abcd", api_key_fingerprint=None, key_version=1,
        extra={}, status="ok", last_checked_at=None, last_error=None,
        created_at=now, updated_at=now,
    )
    binding = SimpleNamespace(
        purpose="decision", model_id="gemini-3.5-flash", params={}, fallback_model_id=None,
        input_price_per_mtok=Decimal("0.1"), output_price_per_mtok=Decimal("0.4"),
        active=True, updated_at=now,
    )
    assert ProviderConfigService._binding_read(binding, credential).calibrated is False


# --------------------------------------------------------------------------- #
# model discovery (the wizard's list)
# --------------------------------------------------------------------------- #

async def test_discovery_sends_no_filter_parameter_and_keeps_text_models_only() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["params"] = dict(request.url.params)
        seen["header"] = request.headers.get("x-goog-api-key")
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "models/gemini-3.5-flash", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.5-flash-image", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-2.5-flash-preview-tts", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/text-embedding-9", "supportedGenerationMethods": ["embedContent"]},
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        entries = await _discover_google(client, BASE, KEY, None)

    assert "filter" not in seen["params"]  # Google answers an unknown parameter with HTTP 400
    assert seen["header"] == KEY and "key" not in seen["params"]
    by_id = {entry.id: {p.value for p in entry.purposes} for entry in entries}
    assert by_id["gemini-3.5-flash"] == {"generation", "decision", "groundedness"}
    assert by_id["text-embedding-9"] == {"embedding"}
    # Image and speech models advertise generateContent but can't route a ticket.
    assert "gemini-3.5-flash-image" not in by_id
    assert "gemini-2.5-flash-preview-tts" not in by_id


# --------------------------------------------------------------------------- #
# shared prompt / parsing
# --------------------------------------------------------------------------- #

def test_the_prompt_lists_team_descriptions_and_the_score_rubric() -> None:
    prompt = decision_prompt("my invoice is wrong", QUESTIONS)
    assert "my invoice is wrong" in prompt
    assert "- billing:" in prompt  # a dict of criteria is one option per line, with its meaning
    assert "Answer with a number from 0 to 2" in prompt and "2 = Fully blocked" in prompt
    assert "Yes means:" in prompt


def test_an_answer_naming_an_unlisted_choice_falls_back_to_the_most_likely_option() -> None:
    answers = answers_from_json(
        {"team": {"choice": "nonsense", "confidence": 2, "probabilities": {"billing": 3, "x": 9}}},
        QUESTIONS[:1],
    )
    team = answers["team"]
    assert team.choice == "billing" and "x" not in team.probabilities
    assert team.confidence == 1.0  # clamped


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ({"probability": 0.9}, 0.9),
        ({"noul": 0.2}, 0.2),
        # The shape a hosted chat model really returned for a groundedness check.
        ({"probabilities": {"Yes": 0.97, "No": 0.03}, "answer": "Yes", "confidence": 0.97}, 0.97),
        ({"probabilities": {"true": 0.6, "false": 0.2}}, pytest.approx(0.75)),
        ({"answer": "yes", "confidence": 0.8}, 0.8),
        ({"answer": "No", "confidence": 0.9}, pytest.approx(0.1)),
        ({"answer": True}, 1.0),
        ({"answer": False, "confidence": 0.7}, pytest.approx(0.3)),
        ({"explanation": "no verdict here"}, None),
    ],
)
def test_a_yes_no_answer_is_read_whatever_shape_the_model_used(
    item: dict[str, object], expected: float | None
) -> None:
    from app.providers.decision_json import yes_probability

    assert yes_probability(item) == expected
