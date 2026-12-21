"""Offline unit tests for the answering service pipeline.

No network, no database. Providers and DB are fully stubbed.

Covers:
- Citation index -> chunk id mapping (valid, out-of-range, uuid string)
- Non-null answer with zero citations -> gate failure
- Groundedness below threshold -> escalated
- Groundedness above threshold -> pending
- Empty retrieval -> refusal, generator never called
- Generator returning malformed JSON -> escalated (not 500)
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.providers.base import (
    DecisionAnswer,
    DecisionResult,
    GenerationResult,
)
from app.services.answering import (
    _build_query,
    validate_citations,
)
from app.services.retrieval import RetrievedChunk


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def _make_chunk(content: str = "Some content") -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        document_title="Doc",
        content=content,
        section_path=None,
        chunk_index=0,
        score=0.9,
    )


def _make_chunks(n: int = 3) -> list[RetrievedChunk]:
    return [_make_chunk(f"Content {i}") for i in range(n)]


# --------------------------------------------------------------------------- #
# citation validation — pure function
# --------------------------------------------------------------------------- #

class TestValidateCitations:
    def test_valid_integer_index(self) -> None:
        chunks = _make_chunks(3)
        ids, ok = validate_citations(["1", "2"], chunks)
        assert ok is True
        assert ids == [str(chunks[0].chunk_id), str(chunks[1].chunk_id)]

    def test_bracket_integer_index(self) -> None:
        chunks = _make_chunks(3)
        ids, ok = validate_citations(["[1]", "[3]"], chunks)
        assert ok is True
        assert ids[0] == str(chunks[0].chunk_id)
        assert ids[1] == str(chunks[2].chunk_id)

    def test_out_of_range_index(self) -> None:
        chunks = _make_chunks(2)
        ids, ok = validate_citations(["5"], chunks)
        assert ok is False
        assert ids == []

    def test_valid_chunk_uuid_string(self) -> None:
        chunks = _make_chunks(2)
        cid = str(chunks[1].chunk_id)
        ids, ok = validate_citations([cid], chunks)
        assert ok is True
        assert ids == [cid]

    def test_unknown_uuid_string(self) -> None:
        chunks = _make_chunks(2)
        ids, ok = validate_citations([str(uuid.uuid4())], chunks)
        assert ok is False
        assert ids == []

    def test_mixed_valid_invalid(self) -> None:
        chunks = _make_chunks(3)
        ids, ok = validate_citations(["1", "99"], chunks)
        assert ok is False
        # The valid one is still returned.
        assert str(chunks[0].chunk_id) in ids

    def test_empty_citations(self) -> None:
        chunks = _make_chunks(2)
        ids, ok = validate_citations([], chunks)
        assert ok is True  # no invalid citations, but ids is empty
        assert ids == []

    def test_deduplication(self) -> None:
        chunks = _make_chunks(2)
        ids, ok = validate_citations(["1", "1", "[1]"], chunks)
        assert ok is True
        assert len(ids) == 1

    def test_zero_chunks_any_index_invalid(self) -> None:
        ids, ok = validate_citations(["1"], [])
        assert ok is False

    def test_zero_chunks_empty_citations_ok(self) -> None:
        ids, ok = validate_citations([], [])
        assert ok is True
        assert ids == []


# --------------------------------------------------------------------------- #
# _build_query
# --------------------------------------------------------------------------- #

class TestBuildQuery:
    def _mock_ticket(self, subject: str = "Issue", body: str = "Body text") -> Any:
        t = MagicMock()
        t.subject = subject
        t.body = body
        return t

    def _mock_message(self, body: str, is_internal: bool = False) -> Any:
        m = MagicMock()
        m.body = body
        m.is_internal = is_internal
        return m

    def test_subject_and_body_included(self) -> None:
        ticket = self._mock_ticket("My problem", "Details here")
        result = _build_query(ticket, [])
        assert "My problem" in result
        assert "Details here" in result

    def test_internal_messages_excluded(self) -> None:
        ticket = self._mock_ticket()
        messages = [
            self._mock_message("Internal note", is_internal=True),
            self._mock_message("User reply", is_internal=False),
        ]
        result = _build_query(ticket, messages)
        assert "Internal note" not in result
        assert "User reply" in result

    def test_max_two_messages(self) -> None:
        ticket = self._mock_ticket()
        messages = [
            self._mock_message(f"Message {i}", is_internal=False) for i in range(5)
        ]
        result = _build_query(ticket, messages)
        # Last 2 non-internal messages only.
        assert "Message 3" in result
        assert "Message 4" in result
        assert "Message 0" not in result
        assert "Message 1" not in result
        assert "Message 2" not in result


# --------------------------------------------------------------------------- #
# suggest() pipeline integration (providers stubbed, DB mocked)
# --------------------------------------------------------------------------- #

def _make_gen_result(
    answer: str | None = "Here is the answer [1]",
    citations: list[str] | None = None,
    confidence: float = 0.8,
    model: str = "fake-generation",
) -> GenerationResult:
    return GenerationResult(
        answer=answer,
        citations=citations if citations is not None else (["1"] if answer else []),
        confidence=confidence,
        needs_human=False,
        model=model,
        input_tokens=10,
        output_tokens=20,
        latency_ms=5,
        cost_usd=0.0,
        raw='{"answer": "...", "citations": ["1"], "confidence": 0.8, "needs_human": false}',
    )


def _make_dec_result(probability: float = 0.90) -> DecisionResult:
    return DecisionResult(
        answers={
            "grounded": DecisionAnswer(
                key="grounded",
                type="noul",
                confidence=0.95,
                probability=probability,
            )
        },
        model="fake-decision",
        latency_ms=3,
        input_tokens=5,
        cost_usd=0.0,
    )


def _make_session_mock() -> AsyncMock:
    session = AsyncMock()
    # flush() must be awaitable.
    session.flush = AsyncMock()
    session.add = MagicMock()
    # scalar() used by list_messages -> empty list handled by list_messages mock.
    return session


@pytest.fixture()
def ticket_mock():
    t = MagicMock()
    t.id = uuid.uuid4()
    t.subject = "Login broken"
    t.body = "I cannot log in after the last update."
    t.org_id = uuid.uuid4()
    return t


@pytest.fixture()
def org_id():
    return uuid.uuid4()


@pytest.fixture()
def chunks():
    return _make_chunks(3)


class TestSuggestPipeline:
    """Integration tests for suggest() with stubbed providers and repositories."""

    @pytest.mark.asyncio
    async def test_empty_retrieval_returns_escalated_no_generator_call(
        self, ticket_mock, org_id
    ) -> None:
        session = _make_session_mock()
        created_suggestion = MagicMock()
        created_suggestion.status = "escalated"
        created_suggestion.answer = None

        with (
            patch(
                "app.services.answering.search", new_callable=AsyncMock, return_value=[]
            ),
            patch(
                "app.services.answering.get_generation_provider"
            ) as mock_gen_factory,
            patch(
                "app.services.answering.suggestions_repo.create_suggestion",
                new_callable=AsyncMock,
                return_value=created_suggestion,
            ) as mock_create,
        ):
            from app.services.answering import suggest

            result = await suggest(
                session,
                ticket=ticket_mock,
                recent_messages=[],
                org_id=org_id,
            )

        # Generator must NOT have been called.
        mock_gen_factory.assert_not_called()
        # Suggestion must be escalated.
        mock_create.assert_awaited_once()
        call_kwargs = mock_create.call_args.kwargs
        assert call_kwargs["status"] == "escalated"
        assert call_kwargs["answer"] is None
        assert result.status == "escalated"

    @pytest.mark.asyncio
    async def test_groundedness_above_threshold_pending(
        self, ticket_mock, org_id, chunks
    ) -> None:
        session = _make_session_mock()
        gen_result = _make_gen_result(citations=["1"])
        dec_result = _make_dec_result(probability=0.95)
        created = MagicMock()
        created.status = "pending"

        with (
            patch(
                "app.services.answering.search",
                new_callable=AsyncMock,
                return_value=chunks,
            ),
            patch(
                "app.services.answering.get_generation_provider"
            ) as mock_gen_factory,
            patch(
                "app.services.answering.get_decision_provider"
            ) as mock_dec_factory,
            patch(
                "app.services.answering.mc_repo.record",
                new_callable=AsyncMock,
            ),
            patch(
                "app.services.answering.suggestions_repo.create_suggestion",
                new_callable=AsyncMock,
                return_value=created,
            ) as mock_create,
        ):
            mock_gen_factory.return_value.answer = AsyncMock(return_value=gen_result)
            mock_dec_factory.return_value.decide = AsyncMock(return_value=dec_result)

            from app.services.answering import suggest

            result = await suggest(
                session,
                ticket=ticket_mock,
                recent_messages=[],
                org_id=org_id,
            )

        call_kwargs = mock_create.call_args.kwargs
        assert call_kwargs["status"] == "pending"
        assert result.status == "pending"

    @pytest.mark.asyncio
    async def test_groundedness_below_threshold_escalated(
        self, ticket_mock, org_id, chunks
    ) -> None:
        session = _make_session_mock()
        gen_result = _make_gen_result(citations=["1"])
        # P(supported) = 0.70 < 0.85 threshold.
        dec_result = _make_dec_result(probability=0.70)
        created = MagicMock()
        created.status = "escalated"

        with (
            patch(
                "app.services.answering.search",
                new_callable=AsyncMock,
                return_value=chunks,
            ),
            patch(
                "app.services.answering.get_generation_provider"
            ) as mock_gen_factory,
            patch(
                "app.services.answering.get_decision_provider"
            ) as mock_dec_factory,
            patch(
                "app.services.answering.mc_repo.record",
                new_callable=AsyncMock,
            ),
            patch(
                "app.services.answering.suggestions_repo.create_suggestion",
                new_callable=AsyncMock,
                return_value=created,
            ) as mock_create,
        ):
            mock_gen_factory.return_value.answer = AsyncMock(return_value=gen_result)
            mock_dec_factory.return_value.decide = AsyncMock(return_value=dec_result)

            from app.services.answering import suggest

            result = await suggest(
                session,
                ticket=ticket_mock,
                recent_messages=[],
                org_id=org_id,
            )

        call_kwargs = mock_create.call_args.kwargs
        assert call_kwargs["status"] == "escalated"
        assert result.status == "escalated"

    @pytest.mark.asyncio
    async def test_zero_valid_citations_escalated(
        self, ticket_mock, org_id, chunks
    ) -> None:
        """Non-null answer with no valid citations -> gate failure -> escalated."""
        session = _make_session_mock()
        # Model returns citation index 99 which is out of range.
        gen_result = _make_gen_result(answer="Claim made here", citations=["99"])
        dec_result = _make_dec_result(probability=0.95)
        created = MagicMock()
        created.status = "escalated"

        with (
            patch(
                "app.services.answering.search",
                new_callable=AsyncMock,
                return_value=chunks,
            ),
            patch(
                "app.services.answering.get_generation_provider"
            ) as mock_gen_factory,
            patch(
                "app.services.answering.get_decision_provider"
            ) as mock_dec_factory,
            patch(
                "app.services.answering.mc_repo.record",
                new_callable=AsyncMock,
            ),
            patch(
                "app.services.answering.suggestions_repo.create_suggestion",
                new_callable=AsyncMock,
                return_value=created,
            ) as mock_create,
        ):
            mock_gen_factory.return_value.answer = AsyncMock(return_value=gen_result)
            mock_dec_factory.return_value.decide = AsyncMock(return_value=dec_result)

            from app.services.answering import suggest

            result = await suggest(
                session,
                ticket=ticket_mock,
                recent_messages=[],
                org_id=org_id,
            )

        call_kwargs = mock_create.call_args.kwargs
        assert call_kwargs["status"] == "escalated"

    @pytest.mark.asyncio
    async def test_model_null_answer_escalated_no_decision_call(
        self, ticket_mock, org_id, chunks
    ) -> None:
        """Model returns null answer (insufficient context) -> escalated without decision call."""
        session = _make_session_mock()
        gen_result = _make_gen_result(answer=None, citations=[])
        created = MagicMock()
        created.status = "escalated"

        with (
            patch(
                "app.services.answering.search",
                new_callable=AsyncMock,
                return_value=chunks,
            ),
            patch(
                "app.services.answering.get_generation_provider"
            ) as mock_gen_factory,
            patch(
                "app.services.answering.get_decision_provider"
            ) as mock_dec_factory,
            patch(
                "app.services.answering.mc_repo.record",
                new_callable=AsyncMock,
            ),
            patch(
                "app.services.answering.suggestions_repo.create_suggestion",
                new_callable=AsyncMock,
                return_value=created,
            ) as mock_create,
        ):
            mock_gen_factory.return_value.answer = AsyncMock(return_value=gen_result)

            from app.services.answering import suggest

            result = await suggest(
                session,
                ticket=ticket_mock,
                recent_messages=[],
                org_id=org_id,
            )

        # Decision provider should NOT have been called.
        mock_dec_factory.assert_not_called()
        call_kwargs = mock_create.call_args.kwargs
        assert call_kwargs["status"] == "escalated"

    @pytest.mark.asyncio
    async def test_malformed_json_from_generator_escalated_not_500(
        self, ticket_mock, org_id, chunks
    ) -> None:
        """When the generator raises or returns garbage -> _safe_suggest -> escalated, not 500."""
        session = _make_session_mock()
        created = MagicMock()
        created.status = "escalated"

        with (
            patch(
                "app.services.answering.search",
                new_callable=AsyncMock,
                return_value=chunks,
            ),
            patch(
                "app.services.answering.get_generation_provider"
            ) as mock_gen_factory,
            patch(
                "app.services.answering.mc_repo.record",
                new_callable=AsyncMock,
            ),
            patch(
                "app.services.answering.suggestions_repo.create_suggestion",
                new_callable=AsyncMock,
                return_value=created,
            ) as mock_create,
        ):
            # Simulate malformed response (raises ValueError).
            mock_gen_factory.return_value.answer = AsyncMock(
                side_effect=ValueError("malformed JSON")
            )

            from app.services.answering import _safe_suggest

            result = await _safe_suggest(
                session,
                ticket=ticket_mock,
                recent_messages=[],
                org_id=org_id,
            )

        # Must persist an escalated suggestion, not propagate the exception.
        mock_create.assert_awaited_once()
        call_kwargs = mock_create.call_args.kwargs
        assert call_kwargs["status"] == "escalated"
        assert result.status == "escalated"


class TestShortenedCitationIds:
    def test_an_eight_character_prefix_resolves_to_the_chunk(self) -> None:
        chunks = _make_chunks(3)
        prefix = str(chunks[1].chunk_id)[:8]
        ids, ok = validate_citations([prefix], chunks)
        assert ok is True
        assert ids == [str(chunks[1].chunk_id)]

    def test_a_prefix_shorter_than_eight_is_rejected(self) -> None:
        chunks = _make_chunks(3)
        ids, ok = validate_citations([str(chunks[0].chunk_id)[:6]], chunks)
        assert ok is False
        assert ids == []

    def test_an_unknown_prefix_is_rejected(self) -> None:
        ids, ok = validate_citations(["deadbeef"], _make_chunks(3))
        assert ok is False
        assert ids == []


class TestStripCitationMarkers:
    def test_full_and_short_ids_and_numbers_are_removed(self) -> None:
        from app.services.answering import strip_citation_markers

        text = (
            "Holds drop off on their own [e1526873-e71a-4798-a0ff-186f9b34efb7]. "
            "Refunds take 5 days [6fae7ac3] and an email follows [2]."
        )
        assert strip_citation_markers(text) == (
            "Holds drop off on their own. Refunds take 5 days and an email follows."
        )

    def test_markdown_and_other_brackets_are_kept(self) -> None:
        from app.services.answering import strip_citation_markers

        text = "## Steps\n1. Open **Settings** [Billing] and click [Save]\n- done [1]"
        assert strip_citation_markers(text) == (
            "## Steps\n1. Open **Settings** [Billing] and click [Save]\n- done"
        )
