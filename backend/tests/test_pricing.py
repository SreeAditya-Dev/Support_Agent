"""Pricing table: the ledger stores what the provider reports, so cost math
must be covered here rather than inferred in the aggregation layer."""

from __future__ import annotations

import pytest

from app.services.pricing import estimate_cost


def test_claude_haiku_prices_input_and_output():
    # $1/MTok in + $5/MTok out.
    assert estimate_cost("claude-haiku-5-5", 1_000_000, 1_000_000) == pytest.approx(6.0)


def test_small_call_keeps_sub_cent_precision():
    # 1k input + 200 output = $0.001 + $0.001.
    assert estimate_cost("claude-haiku-5-5", 1_000, 200) == pytest.approx(0.002)


def test_gemini_decision_prices_input_only():
    # The Decisions API returns no output tokens.
    assert estimate_cost("gemini-decision-1", 1_000_000, 0) == pytest.approx(0.30)


def test_embedding_model_is_free_on_dev_tier():
    assert estimate_cost("nvidia/nemotron-3.5-embed-8b", 50_000, 0) == 0.0


def test_unknown_model_is_free():
    # A new adapter must not invent spend before its price row is added.
    assert estimate_cost("some-new-model", 123_456, 789) == 0.0


def test_negative_token_counts_are_clamped():
    assert estimate_cost("claude-haiku-5-5", -10, -10) == 0.0
