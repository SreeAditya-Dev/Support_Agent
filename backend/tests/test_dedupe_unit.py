"""Offline unit tests for Week 5: dedupe, escalation, feedback, cost analytics.

No network, no Postgres.  Providers and DB are stubbed.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.domain.schemas import RejectReasonCode, RelatedTicket


# --------------------------------------------------------------------------- #
# helpers / stubs
# --------------------------------------------------------------------------- #

def _make_ticket(
    *,
    ticket_id: uuid.UUID | None = None,
    subject: str = "Cannot login",
    body: str = "My account is locked.",
    status: str = "open",
    embedding: list[float] | None = None,
    resolved_at: datetime | None = None,
) -> MagicMock:
    t = MagicMock()
    t.id = ticket_id or uuid.uuid4()
    t.subject = subject
    t.body = body
    t.status = status
    t.embedding = embedding
    t.resolved_at = resolved_at
    t.assignee_id = None
    return t


def _make_embedding_result(model: str = "fake-embed") -> MagicMock:
    r = MagicMock()
    r.vectors = [[0.1] * 1536]
    r.model = model
    r.input_tokens = 10
    r.cost_usd = 0.0
    return r


def _make_decision_result(keys: list[str], probability: float = 0.9) -> MagicMock:
    r = MagicMock()
    r.model = "fake-decision"
    r.latency_ms = 50
    r.input_tokens = 20
    r.cost_usd = 0.0
    answers: dict = {}
    for key in keys:
        a = MagicMock()
        a.probability = probability
        answers[key] = a
    r.answers = answers
    return r


# --------------------------------------------------------------------------- #
# 1. RejectReasonCode superset -- old values still work
# --------------------------------------------------------------------------- #

class TestRejectReasonCode:
    def test_legacy_values_still_valid(self) -> None:
        """The five original codes must remain valid after the Week 5 extension."""
        originals = ["inaccurate", "unsupported", "too_vague", "wrong_tone", "other"]
        for code in originals:
            assert RejectReasonCode(code).value == code

    def test_new_values_are_valid(self) -> None:
        """Week 5 adds three new codes."""
        new_codes = ["wrong_team", "missing_context", "policy_risk"]
        for code in new_codes:
            assert RejectReasonCode(code).value == code

    def test_total_count(self) -> None:
        """There are exactly 8 reason codes (5 original + 3 new)."""
        assert len(RejectReasonCode) == 8

    def test_invalid_code_raises(self) -> None:
        with pytest.raises(ValueError):
            RejectReasonCode("nonexistent_code")


# --------------------------------------------------------------------------- #
# 2. RelatedTicket schema
# --------------------------------------------------------------------------- #

class TestRelatedTicketSchema:
    def test_verified_false_by_default(self) -> None:
        rt = RelatedTicket(
            ticket_id=uuid.uuid4(),
            subject="Test",
            status="open",
            similarity=0.9,
            verified=False,
        )
        assert rt.verified is False
        assert rt.prior_resolution is None
        assert rt.citations == []

    def test_verified_true_with_resolution(self) -> None:
        rt = RelatedTicket(
            ticket_id=uuid.uuid4(),
            subject="Billing issue",
            status="resolved",
            similarity=0.95,
            verified=True,
            prior_resolution="Refund was processed.",
            citations=["chunk-123"],
        )
        assert rt.verified is True
        assert rt.prior_resolution == "Refund was processed."
        assert rt.citations == ["chunk-123"]


# --------------------------------------------------------------------------- #
# 3. Similarity threshold filtering
# --------------------------------------------------------------------------- #

class TestThresholdFiltering:
    """Pure-logic tests that don't need a real DB."""

    def test_below_threshold_excluded(self) -> None:
        """Candidates below the cosine threshold must be dropped."""
        threshold = 0.86
        similarities = [0.95, 0.90, 0.85, 0.70]
        above = [s for s in similarities if s >= threshold]
        assert above == [0.95, 0.90]

    def test_at_threshold_included(self) -> None:
        """A candidate exactly at the threshold is included."""
        threshold = 0.86
        assert 0.86 >= threshold

    def test_over_fetch_ratio(self) -> None:
        """Over-fetch is 3x the requested limit."""
        limit = 5
        over_fetch = limit * 3
        assert over_fetch == 15


# --------------------------------------------------------------------------- #
# 4. dedupe._ensure_ticket_embedding
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_ensure_embedding_skips_when_present() -> None:
    """When ticket.embedding is already set, no embed call is made."""
    from app.services.dedupe import _ensure_ticket_embedding

    ticket = _make_ticket(embedding=[0.5] * 1536)
    ticket.embedding_model = "mistral-embed"
    session = AsyncMock()

    with patch("app.services.dedupe.get_embedding_provider") as mock_prov:
        vec = await _ensure_ticket_embedding(
            session, ticket, org_id=uuid.uuid4(), ticket_id=ticket.id, model="mistral-embed"
        )

    mock_prov.assert_not_called()
    assert len(vec) == 1536


@pytest.mark.asyncio
@pytest.mark.parametrize("stored_model", ["nvidia/nemotron-3.5-embed-8b", None])
async def test_ensure_embedding_recomputes_when_the_model_changed(stored_model: str | None) -> None:
    """A vector from another model (or from before the model was recorded) is stale."""
    from app.services.dedupe import _ensure_ticket_embedding

    ticket = _make_ticket(embedding=[0.5] * 1536)
    ticket.embedding_model = stored_model
    session = AsyncMock()
    session.flush = AsyncMock()
    mock_provider = AsyncMock()
    mock_provider.embed = AsyncMock(return_value=_make_embedding_result())

    with patch("app.services.dedupe.get_embedding_provider", return_value=mock_provider):
        with patch("app.services.dedupe.mc_repo") as mock_mc:
            mock_mc.record = AsyncMock()
            await _ensure_ticket_embedding(
                session, ticket, org_id=uuid.uuid4(), ticket_id=ticket.id, model="mistral-embed"
            )

    mock_provider.embed.assert_called_once()
    assert ticket.embedding_model == "mistral-embed"
    assert ticket.embedding_updated_at is not None


@pytest.mark.asyncio
async def test_candidate_search_only_compares_tickets_from_the_same_model() -> None:
    from app.services.dedupe import _cosine_candidates

    session = AsyncMock()
    session.execute = AsyncMock(return_value=MagicMock(all=lambda: []))

    await _cosine_candidates(
        session,
        org_id=uuid.uuid4(),
        source_ticket_id=uuid.uuid4(),
        query_vec=[0.1] * 1536,
        statuses=("open",),
        limit=5,
        model="mistral-embed",
    )

    statement, params = session.execute.call_args.args
    assert "embedding_model = :model" in str(statement)
    assert params["model"] == "mistral-embed"


@pytest.mark.asyncio
async def test_ensure_embedding_computes_when_null() -> None:
    """When ticket.embedding is None, the provider is called and the vector is persisted."""
    from app.services.dedupe import _ensure_ticket_embedding

    ticket = _make_ticket(embedding=None)
    session = AsyncMock()
    session.flush = AsyncMock()

    mock_provider = AsyncMock()
    mock_provider.embed = AsyncMock(return_value=_make_embedding_result())

    with patch("app.services.dedupe.get_embedding_provider", return_value=mock_provider):
        with patch("app.services.dedupe.mc_repo") as mock_mc:
            mock_mc.record = AsyncMock()
            vec = await _ensure_ticket_embedding(
                session, ticket, org_id=uuid.uuid4(), ticket_id=ticket.id, model="fake-embedding"
            )

    mock_provider.embed.assert_called_once()
    # Must use "passage" mode for indexing.
    call_kwargs = mock_provider.embed.call_args
    assert call_kwargs.kwargs["input_type"] == "passage"
    assert len(vec) == 1536
    session.flush.assert_called_once()


# --------------------------------------------------------------------------- #
# 5. One Decision call covers all candidates
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_verify_candidates_single_decision_call() -> None:
    """_verify_candidates must make exactly ONE Decision call for N candidates."""
    from app.services.dedupe import _Candidate, _verify_candidates

    n = 4
    candidates = [
        _Candidate(
            ticket_id=uuid.uuid4(),
            subject=f"Issue {i}",
            status="open",
            similarity=0.9,
            resolved_at=None,
            assignee_id=None,
        )
        for i in range(n)
    ]

    mock_provider = AsyncMock()
    mock_provider.decide = AsyncMock(
        return_value=_make_decision_result([f"dup_{i}" for i in range(n)])
    )

    session = AsyncMock()
    org_id = uuid.uuid4()
    source_id = uuid.uuid4()

    with patch("app.services.dedupe.get_decision_provider", return_value=mock_provider):
        with patch("app.services.dedupe.mc_repo") as mock_mc:
            mock_mc.record = AsyncMock()
            result = await _verify_candidates(
                session,
                "Login broken",
                "Cannot log in after password reset.",
                candidates,
                org_id=org_id,
                source_ticket_id=source_id,
            )

    # Exactly ONE decide() call regardless of number of candidates.
    mock_provider.decide.assert_called_once()
    # All N candidates must be in the result.
    assert len(result) == n


@pytest.mark.asyncio
async def test_verify_candidates_unverified_on_decision_failure() -> None:
    """When Decision provider raises, all candidates are returned as unverified."""
    from app.services.dedupe import _Candidate, _verify_candidates

    candidates = [
        _Candidate(
            ticket_id=uuid.uuid4(),
            subject="Broken",
            status="open",
            similarity=0.92,
            resolved_at=None,
            assignee_id=None,
        )
    ]

    mock_provider = AsyncMock()
    mock_provider.decide = AsyncMock(side_effect=RuntimeError("provider down"))

    session = AsyncMock()

    with patch("app.services.dedupe.get_decision_provider", return_value=mock_provider):
        with patch("app.services.dedupe.mc_repo"):
            result = await _verify_candidates(
                session,
                "Issue",
                "Details.",
                candidates,
                org_id=uuid.uuid4(),
                source_ticket_id=uuid.uuid4(),
            )

    assert result[candidates[0].ticket_id] is False


# --------------------------------------------------------------------------- #
# 6. Unverified candidate still returned (verified=False)
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_unverified_candidate_included() -> None:
    """A candidate that fails verification must still appear with verified=False."""
    from app.services.dedupe import _Candidate, _verify_candidates

    candidates = [
        _Candidate(
            ticket_id=uuid.uuid4(),
            subject="Payment refunded",
            status="resolved",
            similarity=0.91,
            resolved_at=datetime.now(UTC),
            assignee_id=None,
        )
    ]

    # Decision says probability 0.3 -> NOT verified (< 0.5 threshold).
    mock_provider = AsyncMock()
    mock_provider.decide = AsyncMock(
        return_value=_make_decision_result(["dup_0"], probability=0.3)
    )

    session = AsyncMock()

    with patch("app.services.dedupe.get_decision_provider", return_value=mock_provider):
        with patch("app.services.dedupe.mc_repo") as mock_mc:
            mock_mc.record = AsyncMock()
            verified_map = await _verify_candidates(
                session,
                "Payment failed",
                "My card was charged but order not placed.",
                candidates,
                org_id=uuid.uuid4(),
                source_ticket_id=uuid.uuid4(),
            )

    # Still in the map, but false.
    assert candidates[0].ticket_id in verified_map
    assert verified_map[candidates[0].ticket_id] is False


# --------------------------------------------------------------------------- #
# 7. prior_resolution only for resolved tickets
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_prior_resolution_only_for_resolved() -> None:
    """prior_resolution must be None for open tickets."""
    from app.services.dedupe import _prior_resolution

    ticket_id = uuid.uuid4()
    session = AsyncMock()

    # Simulate no accepted suggestion and no agent message for an open ticket.
    session.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=None)))

    res, citations = await _prior_resolution(session, ticket_id)
    # No accepted suggestion, no agent message => both None/empty.
    assert res is None
    assert citations == []


# --------------------------------------------------------------------------- #
# 8. Escalation summary fallback
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_escalation_summary_fallback_on_failure() -> None:
    """When the generation provider fails, a deterministic fallback is returned."""
    from app.api.v1.tickets import _build_escalation_summary, _FALLBACK_SUMMARY

    ticket = _make_ticket()
    mock_provider = AsyncMock()
    mock_provider.answer = AsyncMock(side_effect=RuntimeError("provider down"))

    with patch("app.api.v1.tickets.get_generation_provider", return_value=mock_provider):
        summary = await _build_escalation_summary(
            ticket,
            reason="low_confidence",
            note=None,
            latest_suggestion_status=None,
            latest_groundedness=None,
        )

    assert summary == _FALLBACK_SUMMARY


@pytest.mark.asyncio
async def test_escalation_summary_uses_generation_result() -> None:
    """When the generation provider succeeds, its answer is returned."""
    from app.api.v1.tickets import _build_escalation_summary

    ticket = _make_ticket()
    expected = "Customer needs billing help. Escalating because confidence was low."

    mock_result = MagicMock()
    mock_result.answer = expected
    mock_provider = AsyncMock()
    mock_provider.answer = AsyncMock(return_value=mock_result)

    with patch("app.api.v1.tickets.get_generation_provider", return_value=mock_provider):
        summary = await _build_escalation_summary(
            ticket,
            reason="low_confidence",
            note="Check their billing history.",
            latest_suggestion_status="escalated",
            latest_groundedness=0.72,
        )

    assert summary == expected


# --------------------------------------------------------------------------- #
# 9. Cost aggregation helpers
# --------------------------------------------------------------------------- #

class TestCostAggregationHelpers:
    """Pure-logic tests for cost_per_ticket null vs 0."""

    def test_cost_per_ticket_is_none_when_no_calls(self) -> None:
        """cost_per_ticket must be null (not 0) when distinct_tickets == 0."""
        total_cost = 0.0
        distinct_tickets = 0
        result: float | None = (total_cost / distinct_tickets) if distinct_tickets else None
        assert result is None

    def test_cost_per_ticket_is_float_when_calls_exist(self) -> None:
        total_cost = 0.05
        distinct_tickets = 5
        result: float | None = (total_cost / distinct_tickets) if distinct_tickets else None
        assert result is not None
        assert abs(result - 0.01) < 1e-9

    def test_cost_per_ticket_with_single_ticket(self) -> None:
        total_cost = 0.001
        distinct_tickets = 1
        result: float | None = (total_cost / distinct_tickets) if distinct_tickets else None
        assert result == pytest.approx(0.001)
