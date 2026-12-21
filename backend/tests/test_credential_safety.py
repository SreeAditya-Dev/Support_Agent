"""Provider credentials: the key never leaves, and a custom endpoint cannot SSRF.

Covers two rows of the plan's §12 test table that the unit suite did not reach:
*leak tests* (responses, logs and audit diffs never carry key material) and the
SSRF guard on `base_url` (§8.8). Offline: every host here is a literal IP or
fails before DNS.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

import pytest

from app.core.crypto import REDACTED, redact_key_fields
from app.domain.models import ProviderCredential
from app.domain.schemas import ProviderCredentialRead
from app.services import provider_config
from app.services.provider_config import ProviderConfigService, validate_base_url

PLAINTEXT_KEY = "sk-live-do-not-leak-7f3a9c21"


@pytest.fixture
def credential() -> ProviderCredential:
    now = datetime.now(UTC)
    return ProviderCredential(
        id=uuid.uuid4(),
        org_id=uuid.uuid4(),
        kind="openai",
        label="Primary",
        base_url="https://api.openai.com/v1",
        api_key_ciphertext="gAAAAAB-ciphertext-stand-in",
        api_key_last4=PLAINTEXT_KEY[-4:],
        api_key_fingerprint="a" * 64,
        key_version=1,
        status="ok",
        last_checked_at=now,
        last_error=None,
        extra={},
        created_at=now,
        updated_at=now,
    )


# --------------------------------------------------------------------------- #
# leak tests
# --------------------------------------------------------------------------- #

def test_read_schema_declares_no_key_field() -> None:
    """The response model cannot carry the key, whatever a handler passes it."""
    assert "api_key" not in ProviderCredentialRead.model_fields
    assert "api_key_ciphertext" not in ProviderCredentialRead.model_fields


def test_credential_response_carries_neither_key_nor_ciphertext(
    credential: ProviderCredential,
) -> None:
    body = ProviderConfigService._credential_read(credential).model_dump_json()
    assert PLAINTEXT_KEY not in body
    assert credential.api_key_ciphertext not in body
    # The metadata an admin needs is still there.
    assert '"has_key":true' in body
    assert PLAINTEXT_KEY[-4:] in body


def test_audit_diff_redacts_key_material() -> None:
    diff = {
        "label": "Primary",
        "api_key": PLAINTEXT_KEY,
        "extra": {"authorization": f"Bearer {PLAINTEXT_KEY}"},
        "nested": [{"api_key_ciphertext": "gAAAA"}],
    }
    redacted = redact_key_fields(diff)
    assert PLAINTEXT_KEY not in repr(redacted)
    assert redacted["api_key"] == REDACTED
    assert redacted["extra"]["authorization"] == REDACTED
    assert redacted["nested"][0]["api_key_ciphertext"] == REDACTED
    assert redacted["label"] == "Primary"


def test_log_extras_are_redacted_before_emission(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        logging.getLogger("app.services.provider_config").info(
            "credential saved %s", redact_key_fields({"api_key": PLAINTEXT_KEY})
        )
    assert PLAINTEXT_KEY not in caplog.text
    assert REDACTED in caplog.text


# --------------------------------------------------------------------------- #
# SSRF guard (§8.8)
# --------------------------------------------------------------------------- #

@pytest.fixture
def production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(provider_config, "_is_dev", lambda: False)


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.com/v1",  # plaintext scheme
        "https://127.0.0.1/v1",  # loopback
        "https://10.0.0.1/v1",  # RFC1918
        "https://192.168.1.10/v1",  # RFC1918
        "https://169.254.169.254/latest",  # cloud metadata
        "https://[::1]/v1",  # loopback v6
    ],
)
@pytest.mark.usefixtures("production")
def test_private_and_plaintext_endpoints_are_rejected(url: str) -> None:
    with pytest.raises(ValueError):
        validate_base_url(url)


@pytest.mark.usefixtures("production")
def test_blank_base_url_is_none_not_an_error() -> None:
    assert validate_base_url(None) is None
    assert validate_base_url("   ") is None


def test_localhost_is_allowed_only_in_development(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(provider_config, "_is_dev", lambda: True)
    assert validate_base_url("http://localhost:11434/v1") == "http://localhost:11434/v1"


async def test_changing_the_endpoint_without_a_new_key_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stored key must never follow a changed base URL to a different host."""
    from types import SimpleNamespace
    from uuid import uuid4

    from app.services import provider_config
    from app.services.provider_config import ProviderConfigService

    credential = SimpleNamespace(
        label="Good",
        base_url="https://api.good.example/v1",
        api_key_ciphertext="ciphertext",
        status="ok",
    )
    updates: list[dict[str, object]] = []

    class Repo:
        async def get_by_id(self, *_: object) -> object:
            return credential

        async def update(self, cred: object, **kwargs: object) -> object:
            updates.append(kwargs)
            return cred

    monkeypatch.setattr(provider_config, "validate_base_url", lambda url: url)
    service = object.__new__(ProviderConfigService)
    service.cred_repo = Repo()  # type: ignore[attr-defined]
    args = {"org_id": uuid4(), "actor_id": None, "credential_id": uuid4()}

    with pytest.raises(ValueError, match="API key again"):
        await service.update_credential(
            **args, base_url="https://evil.example/v1", change_base_url=True
        )
    assert updates == []  # nothing was written
