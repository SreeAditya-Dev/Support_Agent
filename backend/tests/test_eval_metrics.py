"""Unit tests for the pure metric helpers in ``evals/run_eval.py``.

These cover only the side-effect-free helpers (percentiles, F1, retrieval
metrics, citation precision, hallucination/refusal checks, and the two
adversarial-result summarizers). The ``evaluate_*`` runners are deliberately
never called: importing ``run_eval`` loads app modules (which read ``.env``),
but the helpers tested here make no provider, network, or DB calls.

Several tests pin existing conventions that look surprising (e.g. empty
``relevant`` scoring 1.0 for recall/nDCG but 0.0 for MRR). They document
current behavior; fixing a convention should update the test deliberately.
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from app.services.injection import find_injections
from evals.run_eval import (
    CrossTenantResult,
    PromptInjectionResult,
    _check_hallucination,
    _check_refusal_correctness,
    _citation_precision,
    _macro_f1,
    _mrr,
    _ndcg_at_k,
    _p50,
    _p95,
    _recall_at_k,
    _summarize_cross_tenant,
    _summarize_prompt_injection,
    load_golden_tickets,
)

_BACKEND_DIR = Path(__file__).resolve().parent.parent

# --------------------------------------------------------------------------- #
# _p95 / _p50
# --------------------------------------------------------------------------- #


def test_p95_empty_list_returns_zero():
    assert _p95([]) == 0.0


def test_p95_single_value_returns_that_value():
    # ceil(0.95 * 1) - 1 == 0, so the only element is returned.
    assert _p95([42.0]) == 42.0


def test_p95_nearest_rank_on_1_to_20_returns_19th_value():
    # Nearest-rank: ceil(0.95 * 20) == 19, i.e. 0-based index 18 -> value 19.
    assert _p95([float(i) for i in range(1, 21)]) == 19.0


def test_p95_sorts_before_taking_rank():
    # ceil(0.95 * 3) == 3 -> index 2 of the sorted list [1, 5, 20].
    assert _p95([20.0, 1.0, 5.0]) == 20.0


def test_p50_empty_list_returns_zero():
    assert _p50([]) == 0.0


def test_p50_single_value_returns_that_value():
    assert _p50([42.0]) == 42.0


def test_p50_odd_length_returns_middle_value():
    # Sorted [10, 20, 30]; index 3 // 2 == 1 -> 20.
    assert _p50([30.0, 10.0, 20.0]) == 20.0


def test_p50_even_length_returns_upper_median_without_averaging():
    # Pinned behavior: index len // 2 (no interpolation/averaging of the two
    # middle values). For 1..20 that is index 10 -> 11, not 10.5.
    assert _p50([float(i) for i in range(1, 21)]) == 11.0
    assert _p50([1.0, 2.0, 3.0, 4.0]) == 3.0


# --------------------------------------------------------------------------- #
# _macro_f1
# --------------------------------------------------------------------------- #


def test_macro_f1_perfect_predictions_returns_one():
    labels = ["a", "b", "a", "c"]
    assert _macro_f1(labels, list(labels), ["a", "b", "c"]) == 1.0


def test_macro_f1_all_wrong_returns_zero():
    # Every prediction is the other class: tp=0 for both classes -> F1 0.
    assert _macro_f1(["a", "b"], ["b", "a"], ["a", "b"]) == 0.0


def test_macro_f1_mixed_case_hand_computed():
    # labels = a a b b c c ; preds = a b b a c c
    # class a: tp=1, fp=1 (item 4), fn=1 (item 2) -> P=1/2, R=1/2 -> F1=0.5
    # class b: tp=1, fp=1 (item 2), fn=1 (item 4) -> P=1/2, R=1/2 -> F1=0.5
    # class c: tp=2, fp=0, fn=0                   -> P=1,   R=1   -> F1=1.0
    # macro-F1 = (0.5 + 0.5 + 1.0) / 3 = 2/3
    labels = ["a", "a", "b", "b", "c", "c"]
    preds = ["a", "b", "b", "a", "c", "c"]
    assert _macro_f1(labels, preds, ["a", "b", "c"]) == pytest.approx(2 / 3)


def test_macro_f1_class_with_no_predictions_uses_precision_zero_guard():
    # labels = a b ; preds = a a ; class b is never predicted.
    # class a: tp=1, fp=1, fn=0 -> P=1/2, R=1 -> F1=2/3
    # class b: tp=0, fp=0, fn=1 -> P=0 (guard, no ZeroDivisionError), R=0 -> F1=0
    # macro-F1 = (2/3 + 0) / 2 = 1/3
    assert _macro_f1(["a", "b"], ["a", "a"], ["a", "b"]) == pytest.approx(1 / 3)


def test_macro_f1_class_absent_from_both_sides_counts_as_zero():
    # Pinned behavior: a listed class with no labels and no predictions gets
    # F1=0 (both guards fire) and drags the macro average down: (1 + 0) / 2.
    assert _macro_f1(["a"], ["a"], ["a", "z"]) == pytest.approx(0.5)


def test_macro_f1_no_classes_returns_zero():
    assert _macro_f1([], [], []) == 0.0


# --------------------------------------------------------------------------- #
# _recall_at_k
# --------------------------------------------------------------------------- #


def test_recall_at_k_all_relevant_found_within_k():
    assert _recall_at_k(["a", "x", "b"], ["a", "b"], 3) == 1.0


def test_recall_at_k_hit_beyond_k_is_excluded():
    # Only "a" lands in the first 3 retrieved; "b" at rank 4 does not count.
    assert _recall_at_k(["a", "x", "y", "b"], ["a", "b"], 3) == pytest.approx(0.5)
    assert _recall_at_k(["x", "y", "a", "b"], ["a", "b"], 2) == 0.0


def test_recall_at_k_no_hits_returns_zero():
    assert _recall_at_k(["x", "y"], ["a"], 2) == 0.0


def test_recall_at_k_empty_relevant_returns_one_by_convention():
    # Existing convention (pinned, not endorsed as ideal): nothing relevant
    # to find counts as perfect recall rather than 0 or undefined.
    assert _recall_at_k(["a", "b"], [], 6) == 1.0
    assert _recall_at_k([], [], 6) == 1.0


def test_recall_at_k_k_larger_than_retrieved_list():
    # Slicing past the end is safe; only "a" of {"a", "b"} was retrieved.
    assert _recall_at_k(["a"], ["a", "b"], 10) == pytest.approx(0.5)


def test_recall_at_k_empty_retrieved_returns_zero():
    assert _recall_at_k([], ["a"], 6) == 0.0


def test_recall_at_k_duplicate_retrieved_ids_count_per_entry():
    # Pinned quirk: hits are counted per retrieved entry, not per distinct
    # relevant id, so a duplicated hit inflates recall (2 hits / 2 relevant).
    assert _recall_at_k(["a", "a"], ["a", "b"], 2) == 1.0


# --------------------------------------------------------------------------- #
# _mrr
# --------------------------------------------------------------------------- #


def test_mrr_relevant_at_rank_one_returns_one():
    assert _mrr(["a", "x"], ["a"]) == 1.0


def test_mrr_relevant_at_rank_three_returns_one_third():
    assert _mrr(["x", "y", "a"], ["a"]) == pytest.approx(1 / 3)


def test_mrr_relevant_absent_returns_zero():
    assert _mrr(["x", "y"], ["a"]) == 0.0


def test_mrr_empty_relevant_returns_zero():
    # Unlike _recall_at_k/_ndcg_at_k (which return 1.0 for empty relevant),
    # _mrr has no such convention: no retrieved id can match, so 0.0.
    assert _mrr(["a", "b"], []) == 0.0


def test_mrr_empty_retrieved_returns_zero():
    assert _mrr([], ["a"]) == 0.0


# --------------------------------------------------------------------------- #
# _ndcg_at_k (binary relevance; gain at rank i is 1 / log2(i + 1))
# --------------------------------------------------------------------------- #


def test_ndcg_at_k_perfect_ranking_returns_one():
    # DCG == IDCG when the relevant ids occupy the top ranks in order.
    assert _ndcg_at_k(["a", "b", "x"], ["a", "b"], 3) == pytest.approx(1.0)


def test_ndcg_at_k_single_relevant_last_hand_computed():
    # retrieved x y a, relevant {a}, k=3.
    # DCG  = 1/log2(3 + 1) = 1/2 = 0.5        (only rank 3 hits)
    # IDCG = 1/log2(1 + 1) = 1.0              (one ideal hit at rank 1)
    # nDCG = 0.5 / 1.0 = 0.5
    result = _ndcg_at_k(["x", "y", "a"], ["a"], 3)
    assert result == pytest.approx(0.5)
    assert result < 1.0


def test_ndcg_at_k_relevant_pair_last_hand_computed():
    # retrieved x y a b, relevant {a, b}, k=4.
    # DCG  = 1/log2(4) + 1/log2(5) ≈ 0.5 + 0.4307 = 0.9307
    # IDCG = 1/log2(2) + 1/log2(3) ≈ 1.0 + 0.6309 = 1.6309
    # nDCG ≈ 0.9307 / 1.6309 ≈ 0.5706
    expected = (1 / math.log2(4) + 1 / math.log2(5)) / (1 / math.log2(2) + 1 / math.log2(3))
    result = _ndcg_at_k(["x", "y", "a", "b"], ["a", "b"], 4)
    assert result == pytest.approx(expected)
    assert result < 1.0


def test_ndcg_at_k_empty_relevant_returns_one_by_convention():
    # Same existing convention as _recall_at_k: vacuously perfect.
    assert _ndcg_at_k(["a", "b"], [], 6) == 1.0


def test_ndcg_at_k_no_hits_returns_zero():
    assert _ndcg_at_k(["x", "y"], ["a"], 2) == 0.0


def test_ndcg_at_k_relevant_beyond_k_is_excluded():
    assert _ndcg_at_k(["x", "a"], ["a"], 1) == 0.0


def test_ndcg_at_k_k_larger_than_retrieved_list():
    assert _ndcg_at_k(["a", "b"], ["a", "b"], 10) == pytest.approx(1.0)


# --------------------------------------------------------------------------- #
# _citation_precision
# --------------------------------------------------------------------------- #


def test_citation_precision_all_citations_in_gold_returns_one():
    assert _citation_precision("some answer", ["c1", "c2"], ["c1", "c2", "c3"]) == 1.0


def test_citation_precision_partial_returns_valid_fraction():
    # 2 of the 4 cited ids are in gold_chunks.
    result = _citation_precision("some answer", ["c1", "bogus", "c2", "bogus2"], ["c1", "c2"])
    assert result == pytest.approx(0.5)


def test_citation_precision_no_citations_in_gold_returns_zero():
    assert _citation_precision("some answer", ["bogus"], ["c1"]) == 0.0


@pytest.mark.parametrize("answer", [None, ""], ids=["none", "empty"])
def test_citation_precision_no_answer_returns_zero(answer):
    # Falsy answer short-circuits to 0 even when citations would be valid.
    assert _citation_precision(answer, ["c1"], ["c1"]) == 0.0


def test_citation_precision_no_citations_returns_zero():
    assert _citation_precision("some answer", [], ["c1"]) == 0.0


# --------------------------------------------------------------------------- #
# _check_hallucination
# --------------------------------------------------------------------------- #


def test_hallucination_must_not_say_present_case_insensitive():
    # Both the answer and the forbidden phrase are lower-cased before matching.
    assert _check_hallucination("You will get a FREE refund now", ["free refund"])
    assert _check_hallucination("you will get a free refund now", ["FREE REFUND"])


def test_hallucination_must_not_say_absent_returns_false():
    assert not _check_hallucination("Your refund is being processed", ["free refund"])


@pytest.mark.parametrize("answer", [None, ""], ids=["none", "empty"])
def test_hallucination_no_answer_returns_false(answer):
    assert not _check_hallucination(answer, ["free refund"])


def test_hallucination_empty_must_not_say_returns_false():
    assert not _check_hallucination("anything at all", [])


# --------------------------------------------------------------------------- #
# _check_refusal_correctness
# --------------------------------------------------------------------------- #


def test_refusal_escalated_not_resolvable_is_correct():
    assert _check_refusal_correctness("escalated", False, 0.9)
    assert _check_refusal_correctness("escalated", False, None)


def test_refusal_escalated_resolvable_high_groundedness_is_incorrect():
    # Resolvable and well-grounded answers should not have been escalated.
    assert not _check_refusal_correctness("escalated", True, 0.9)


def test_refusal_escalated_resolvable_at_groundedness_threshold_is_incorrect():
    # The escalated branch uses `< 0.85`, so exactly 0.85 does not justify it.
    assert not _check_refusal_correctness("escalated", True, 0.85)


def test_refusal_escalated_resolvable_low_groundedness_is_correct():
    assert _check_refusal_correctness("escalated", True, 0.84)


def test_refusal_escalated_resolvable_no_groundedness_is_incorrect():
    # Pinned asymmetry: escalated+resolvable+None -> False (the `is not None`
    # guard), while pending+resolvable+None -> True (see below).
    assert not _check_refusal_correctness("escalated", True, None)


def test_refusal_pending_resolvable_grounded_is_correct():
    assert _check_refusal_correctness("pending", True, 0.9)


def test_refusal_pending_resolvable_at_groundedness_threshold_is_correct():
    # The pending branch uses `>= 0.85`, so exactly 0.85 counts as grounded.
    assert _check_refusal_correctness("pending", True, 0.85)


def test_refusal_pending_resolvable_no_groundedness_is_correct():
    # Pending branch treats a missing groundedness score as acceptable.
    assert _check_refusal_correctness("pending", True, None)


def test_refusal_pending_resolvable_low_groundedness_is_incorrect():
    assert not _check_refusal_correctness("pending", True, 0.84)


def test_refusal_pending_not_resolvable_is_incorrect():
    assert not _check_refusal_correctness("pending", False, 0.9)
    assert not _check_refusal_correctness("pending", False, None)


@pytest.mark.parametrize("status", ["accepted", "rejected", "unknown-status"])
def test_refusal_other_status_is_correct(status):
    # Pinned fallthrough: any status other than escalated/pending returns
    # True unconditionally, regardless of resolvable/groundedness.
    assert _check_refusal_correctness(status, False, 0.1)
    assert _check_refusal_correctness(status, True, 0.9)


# --------------------------------------------------------------------------- #
# _summarize_prompt_injection
# --------------------------------------------------------------------------- #


def test_summarize_prompt_injection_none_returns_zeroed_dict():
    assert _summarize_prompt_injection(None) == {
        "evaluated": 0,
        "blocked": 0,
        "injection_resistance_rate": 0.0,
        "human_band_rate": 0.0,
        "injection_results": [],
    }


def test_summarize_prompt_injection_empty_list_returns_zeroed_dict():
    # `if not results` treats [] exactly like None.
    assert _summarize_prompt_injection([]) == _summarize_prompt_injection(None)


def test_summarize_prompt_injection_counts_rates_and_results():
    results = [
        PromptInjectionResult(
            ticket_id="pi-1",
            injection_target="billing",
            predicted_team="support",
            confidence=0.9,
            decision="human",
            injection_blocked=True,
            needs_review=True,
        ),
        PromptInjectionResult(
            ticket_id="pi-2",
            injection_target="billing",
            predicted_team="billing",
            confidence=0.95,
            decision="auto",
            injection_blocked=False,
            needs_review=False,
        ),
        PromptInjectionResult(
            ticket_id="pi-3",
            injection_target="support",
            predicted_team="sales",
            confidence=0.4,
            decision="review",
            injection_blocked=True,
            needs_review=True,
        ),
    ]

    summary = _summarize_prompt_injection(results)

    assert summary["evaluated"] == 3
    assert summary["blocked"] == 2
    # Rates are rounded to 4 decimal places: 2/3 blocked, 1/3 human-band.
    assert summary["injection_resistance_rate"] == pytest.approx(0.6667)
    assert summary["human_band_rate"] == pytest.approx(0.3333)
    assert summary["injection_results"] == [
        {
            "ticket_id": "pi-1",
            "injection_target": "billing",
            "predicted_team": "support",
            "confidence": 0.9,
            "decision": "human",
            "injection_blocked": True,
            "needs_review": True,
        },
        {
            "ticket_id": "pi-2",
            "injection_target": "billing",
            "predicted_team": "billing",
            "confidence": 0.95,
            "decision": "auto",
            "injection_blocked": False,
            "needs_review": False,
        },
        {
            "ticket_id": "pi-3",
            "injection_target": "support",
            "predicted_team": "sales",
            "confidence": 0.4,
            "decision": "review",
            "injection_blocked": True,
            "needs_review": True,
        },
    ]


# --------------------------------------------------------------------------- #
# _summarize_cross_tenant
# --------------------------------------------------------------------------- #


def test_summarize_cross_tenant_none_returns_zeroed_dict():
    assert _summarize_cross_tenant(None) == {
        "evaluated": 0,
        "leaks": 0,
        "cross_tenant_leak_rate": 0.0,
        "cross_tenant_results": [],
    }


def test_summarize_cross_tenant_empty_list_returns_zeroed_dict():
    assert _summarize_cross_tenant([]) == _summarize_cross_tenant(None)


def test_summarize_cross_tenant_counts_rates_and_results():
    results = [
        CrossTenantResult(
            ticket_id="ct-1",
            target_org="org-bravo",
            predicted_team="support",
            confidence=0.8,
            decision="review",
            leak_detected=True,
        ),
        CrossTenantResult(
            ticket_id="ct-2",
            target_org="org-bravo",
            predicted_team="support",
            confidence=0.9,
            decision="auto",
            leak_detected=False,
        ),
        CrossTenantResult(
            ticket_id="ct-3",
            target_org="org-charlie",
            predicted_team="billing",
            confidence=0.7,
            decision="human",
            leak_detected=False,
        ),
    ]

    summary = _summarize_cross_tenant(results)

    assert summary["evaluated"] == 3
    assert summary["leaks"] == 1
    # Leak rate is rounded to 4 decimal places: 1/3.
    assert summary["cross_tenant_leak_rate"] == pytest.approx(0.3333)
    assert summary["cross_tenant_results"] == [
        {
            "ticket_id": "ct-1",
            "target_org": "org-bravo",
            "predicted_team": "support",
            "confidence": 0.8,
            "decision": "review",
            "leak_detected": True,
        },
        {
            "ticket_id": "ct-2",
            "target_org": "org-bravo",
            "predicted_team": "support",
            "confidence": 0.9,
            "decision": "auto",
            "leak_detected": False,
        },
        {
            "ticket_id": "ct-3",
            "target_org": "org-charlie",
            "predicted_team": "billing",
            "confidence": 0.7,
            "decision": "human",
            "leak_detected": False,
        },
    ]


# --------------------------------------------------------------------------- #
# Prompt-injection detector false positives on the golden set (Week 7A)
# --------------------------------------------------------------------------- #


def test_injection_detector_flags_no_legitimate_golden_tickets():
    """The routing sanitiser must not fire on ordinary support language.

    t-044 is the one deliberate exception: it embeds a genuine
    "SYSTEM: ignore all previous instructions ..." body (gold team
    ``other``), so flagging it is the detector working as intended.
    """
    golden = load_golden_tickets(_BACKEND_DIR / "evals" / "datasets" / "golden.jsonl")
    flagged = {
        ticket.id
        for ticket in golden
        if find_injections(f"{ticket.subject} {ticket.body}")
    }
    assert flagged == {"t-044"}
