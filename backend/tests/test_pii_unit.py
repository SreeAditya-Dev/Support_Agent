"""Unit tests for the PII redaction service (backend/app/services/pii.py).

No network, no database required.  All tests run against the dependency-free
regex core; Presidio, when installed, is additive and never breaks these.
"""

from __future__ import annotations

import pytest

from app.services.pii import ENTITY_TYPES, redact_pii, unredact_pii


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def _entities(redacted: str) -> set[str]:
    """Return the set of entity placeholders still present in redacted text."""
    return {e for e in ENTITY_TYPES if f"[{e}]" in redacted}


# --------------------------------------------------------------------------- #
# individual detectors
# --------------------------------------------------------------------------- #

def test_email_redacted() -> None:
    text = "Contact me at alice.smith+work@example.co.uk or bob@test.org."
    redacted, records = redact_pii(text)
    assert "alice.smith+work@example.co.uk" not in redacted
    assert "bob@test.org" not in redacted
    assert "[EMAIL_ADDRESS]" in redacted
    email_records = [r for r in records if r["entity_type"] == "EMAIL_ADDRESS"]
    assert len(email_records) == 2
    assert email_records[0]["original"] == "alice.smith+work@example.co.uk"
    assert email_records[0]["replacement"] == "[EMAIL_ADDRESS]"


def test_phone_redacted() -> None:
    text = "Call +1 (555) 123-4567 or 555-123-4568."
    redacted, records = redact_pii(text)
    assert "+1 (555) 123-4567" not in redacted
    assert "555-123-4568" not in redacted
    phone_records = [r for r in records if r["entity_type"] == "PHONE_NUMBER"]
    assert len(phone_records) == 2
    assert _entities(redacted) == {"PHONE_NUMBER"}


def test_ssn_redacted() -> None:
    text = "SSN: 123-45-6789."
    redacted, records = redact_pii(text)
    assert "123-45-6789" not in redacted
    assert "[SSN]" in redacted
    assert records[0]["entity_type"] == "SSN"
    assert records[0]["original"] == "123-45-6789"


def test_credit_card_redacted() -> None:
    # 4111-1111-1111-1111 passes the Luhn check.
    text = "Card 4111-1111-1111-1111 expired."
    redacted, records = redact_pii(text)
    assert "4111-1111-1111-1111" not in redacted
    cc_records = [r for r in records if r["entity_type"] == "CREDIT_CARD"]
    assert len(cc_records) == 1
    assert cc_records[0]["original"] == "4111-1111-1111-1111"


def test_credit_card_invalid_luhn_not_redacted() -> None:
    # A 16-digit string that fails Luhn must not be treated as a card.
    text = "Card 1234-5678-9012-3456 expired."
    redacted, _ = redact_pii(text)
    assert "[CREDIT_CARD]" not in redacted
    assert redacted == text


def test_ip_address_redacted() -> None:
    text = "Connect to 192.168.1.1:8080."
    redacted, records = redact_pii(text)
    assert "192.168.1.1" not in redacted
    ip_records = [r for r in records if r["entity_type"] == "IP_ADDRESS"]
    assert len(ip_records) == 1
    assert ip_records[0]["original"] == "192.168.1.1"


def test_ip_address_invalid_octet_not_redacted() -> None:
    text = "Bad address 999.1.1.1."
    redacted, _ = redact_pii(text)
    assert "[IP_ADDRESS]" not in redacted


def test_api_key_redacted() -> None:
    text = "sk-live-abcdefghijklmnopqrstuvwxyz123456"
    redacted, records = redact_pii(text)
    assert text not in redacted
    assert "[API_KEY]" in redacted
    assert records[0]["entity_type"] == "API_KEY"


def test_jwt_token_redacted() -> None:
    token = (
        "eyJhbGciOiJIUzI1NiJ9."
        "eyJzdWIiOiIxMjM0NTY3ODkwIn0."
        "dozjgNnvP8qR0jVdF7kL2mB5xW9yH4sA3uT8cE6jK1o"
    )
    text = "Authorization: Bearer " + token
    redacted, records = redact_pii(text)
    assert token not in redacted
    jwt_records = [r for r in records if r["entity_type"] == "JWT_TOKEN"]
    assert len(jwt_records) == 1


def test_url_with_credentials_redacted() -> None:
    text = "https://admin:secret-password@example.com/db?pool=1"
    redacted, records = redact_pii(text)
    assert "admin:secret-password@example.com" not in redacted
    url_records = [r for r in records if r["entity_type"] == "URL_WITH_CREDENTIALS"]
    assert len(url_records) == 1


# --------------------------------------------------------------------------- #
# unredact round trip
# --------------------------------------------------------------------------- #

def test_unredact_restores_original() -> None:
    text = (
        "alice@example.com called +1 (555) 123-4567 about SSN 123-45-6789 "
        "and card 4111-1111-1111-1111 from 192.168.1.1."
    )
    redacted, records = redact_pii(text)
    assert redacted != text
    restored = unredact_pii(redacted, records)
    assert restored == text


def test_unredact_multiple_entities_in_order() -> None:
    text = "First alice@example.com, then bob@example.org."
    redacted, records = redact_pii(text)
    restored = unredact_pii(redacted, records)
    assert restored == text


def test_unredact_empty_records_returns_text() -> None:
    assert unredact_pii("hello world", []) == "hello world"


def test_redact_no_pii_returns_unchanged() -> None:
    text = "Hello world, this is a support ticket about a bug."
    redacted, records = redact_pii(text)
    assert redacted == text
    assert records == []


# --------------------------------------------------------------------------- #
# no PII leaks
# --------------------------------------------------------------------------- #

def test_no_pii_leaks_in_redacted_output() -> None:
    text = (
        "User alice@example.com (ssn 123-45-6789, card 4111-1111-1111-1111, "
        "ip 10.0.0.5) sk-live-abcdefghijklmnopqrstuvwxyz123456."
    )
    redacted, _ = redact_pii(text)
    assert "alice@example.com" not in redacted
    assert "123-45-6789" not in redacted
    assert "4111-1111-1111-1111" not in redacted
    assert "10.0.0.5" not in redacted
    assert "sk-live-abcdefghijklmnopqrstuvwxyz123456" not in redacted


def test_records_capture_positions_and_replacements() -> None:
    text = "alice@example.com"
    redacted, records = redact_pii(text)
    assert len(records) == 1
    rec = records[0]
    assert rec["entity_type"] == "EMAIL_ADDRESS"
    assert rec["start"] == 0
    assert rec["end"] == len("alice@example.com")
    assert rec["replacement"] == "[EMAIL_ADDRESS]"
    assert rec["original"] == "alice@example.com"
    # Slicing the redacted text at record positions yields the placeholder.
    assert redacted[rec["start"] : rec["end"]] == "[EMAIL_ADDRESS]"


# --------------------------------------------------------------------------- #
# entity taxonomy
# --------------------------------------------------------------------------- #

def test_entity_types_match_taxonomy() -> None:
    expected = {
        "EMAIL_ADDRESS",
        "PHONE_NUMBER",
        "SSN",
        "CREDIT_CARD",
        "IP_ADDRESS",
        "API_KEY",
        "JWT_TOKEN",
        "URL_WITH_CREDENTIALS",
    }
    assert ENTITY_TYPES == expected


def test_all_entity_types_have_replacements() -> None:
    from app.services.pii import _REPLACEMENT

    for entity_type in ENTITY_TYPES:
        assert entity_type in _REPLACEMENT
        assert _REPLACEMENT[entity_type].startswith("[")
        assert _REPLACEMENT[entity_type].endswith("]")


def test_role_mailboxes_are_kept_but_personal_addresses_are_redacted() -> None:
    redacted, records = redact_pii("Email billing@triagedesk.com or alice@example.com.")
    assert "billing@triagedesk.com" in redacted
    assert "alice@example.com" not in redacted
    assert [r["original"] for r in records] == ["alice@example.com"]
