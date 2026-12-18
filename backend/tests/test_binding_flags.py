"""Computed binding flags: priced (§8.7) and calibrated (§8.6)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from app.domain.models import ProviderCredential
from app.services.provider_config import ProviderConfigService


def _credential(kind: str) -> ProviderCredential:
    now = datetime.now(UTC)
    return ProviderCredential(
        id=uuid4(),
        org_id=uuid4(),
        kind=kind,
        label=f"{kind} key",
        base_url=None,
        api_key_ciphertext=None,
        api_key_last4="4f2a",
        api_key_fingerprint=None,
        key_version=1,
        extra={},
        status="ok",
        last_checked_at=None,
        last_error=None,
        created_at=now,
        updated_at=now,
    )


def _binding(
    purpose: str,
    model_id: str,
    *,
    input_price: Decimal | None = None,
    output_price: Decimal | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        purpose=purpose,
        model_id=model_id,
        params={},
        fallback_purpose=None,
        fallback_model_id=None,
        input_price_per_mtok=input_price,
        output_price_per_mtok=output_price,
        active=True,
        updated_at=datetime.now(UTC),
    )


def test_google_decision_binding_is_calibrated_and_priced_from_table() -> None:
    read = ProviderConfigService._binding_read(
        _binding("decision", "gemini-decision-1"), _credential("google")
    )
    assert read.calibrated is True
    assert read.priced is True


def test_chat_model_decision_binding_is_uncalibrated_and_unpriced() -> None:
    read = ProviderConfigService._binding_read(
        _binding("decision", "my-proxy-chat-model"), _credential("openai_compatible")
    )
    assert read.calibrated is False
    assert read.priced is False


def test_generation_chat_binding_is_calibrated_but_unpriced_without_override() -> None:
    read = ProviderConfigService._binding_read(
        _binding("generation", "my-proxy-chat-model"), _credential("openai_compatible")
    )
    assert read.calibrated is True
    assert read.priced is False


def test_binding_override_marks_model_priced() -> None:
    read = ProviderConfigService._binding_read(
        _binding(
            "generation",
            "my-proxy-chat-model",
            input_price=Decimal("0.5"),
            output_price=Decimal("1.5"),
        ),
        _credential("openai_compatible"),
    )
    assert read.priced is True
    assert read.input_price_per_mtok == 0.5
    assert read.output_price_per_mtok == 1.5
