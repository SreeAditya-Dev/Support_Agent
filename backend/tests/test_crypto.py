"""Tests for credential encryption (plan §8.2).

Covers encrypt/decrypt, rotation, ephemeral dev keys, fail-closed startup,
secret redaction, and error handling.
"""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.core.config import Settings
from app.core.crypto import (
    REDACTED,
    CryptoConfigError,
    DecryptionError,
    KeyManager,
    fingerprint,
    last4,
    mask_secret,
    redact_key_fields,
    reset_crypto_cache,
    validate_startup,
)


def _settings(**overrides: object) -> Settings:
    """Settings that ignore the developer's `.env` files."""
    values: dict[str, object] = {"app_env": "production", "credentials_encryption_key": ""}
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


class TestKeyManager:
    """Unit tests for KeyManager."""

    def test_encrypt_decrypt_round_trip(self) -> None:
        key = Fernet.generate_key().decode()
        manager = KeyManager(key, is_dev=False)

        plaintext = "sk-test-1234567890abcdef"
        ciphertext, key_version = manager.encrypt(plaintext)

        assert ciphertext != plaintext
        assert key_version == 1
        assert manager.decrypt(ciphertext, key_version) == plaintext

    def test_fingerprint_stable(self) -> None:
        fp1 = fingerprint("test-key-123")
        fp2 = fingerprint("test-key-123")
        assert fp1 == fp2
        assert len(fp1) == 64  # SHA-256 hex

    def test_last4_extraction(self) -> None:
        assert last4("sk-1234567890") == "7890"
        assert last4("ab") == "ab"
        assert last4("test") == "test"

    def test_ephemeral_key_in_dev(self) -> None:
        manager = KeyManager(None, is_dev=True)
        assert manager.is_ephemeral
        assert manager.primary_version == 0

        ciphertext, key_version = manager.encrypt("test")
        assert key_version == 0
        assert manager.decrypt(ciphertext, 0) == "test"

    def test_ephemeral_key_lost_on_restart(self) -> None:
        manager1 = KeyManager(None, is_dev=True)
        ciphertext, key_version = manager1.encrypt("test")
        assert key_version == 0

        manager2 = KeyManager(None, is_dev=True)
        with pytest.raises(DecryptionError):
            manager2.decrypt(ciphertext, 0)

    def test_no_key_in_production_fails(self) -> None:
        with pytest.raises(CryptoConfigError, match="CREDENTIALS_ENCRYPTION_KEY is required"):
            KeyManager(None, is_dev=False)

    def test_empty_or_invalid_key_rejected(self) -> None:
        with pytest.raises(CryptoConfigError, match="CREDENTIALS_ENCRYPTION_KEY is required"):
            KeyManager("   ", is_dev=False)
        with pytest.raises(CryptoConfigError, match="invalid key"):
            KeyManager("not-a-fernet-key", is_dev=False)

    def test_empty_plaintext_rejected(self) -> None:
        manager = KeyManager(Fernet.generate_key().decode(), is_dev=False)
        with pytest.raises(ValueError, match="Cannot encrypt empty plaintext"):
            manager.encrypt("")

    def test_empty_ciphertext_rejected(self) -> None:
        manager = KeyManager(Fernet.generate_key().decode(), is_dev=False)
        with pytest.raises(DecryptionError, match="Cannot decrypt empty ciphertext"):
            manager.decrypt("", 1)

    def test_invalid_ciphertext(self) -> None:
        manager = KeyManager(Fernet.generate_key().decode(), is_dev=False)
        with pytest.raises(DecryptionError, match="could not be decrypted"):
            manager.decrypt("not-a-valid-token", 1)

    def test_ephemeral_ciphertext_rejected_without_ephemeral_key(self) -> None:
        manager = KeyManager(Fernet.generate_key().decode(), is_dev=False)
        ephemeral = KeyManager(None, is_dev=True)
        ciphertext, _ = ephemeral.encrypt("test")
        with pytest.raises(DecryptionError, match="ephemeral"):
            manager.decrypt(ciphertext, 0)

    def test_multi_key_rotation(self) -> None:
        key1 = Fernet.generate_key().decode()
        key2 = Fernet.generate_key().decode()

        manager1 = KeyManager(key1, is_dev=False)
        ciphertext, key_version = manager1.encrypt("test")
        assert key_version == 1

        manager2 = KeyManager(f"{key2},{key1}", is_dev=False)
        assert manager2.key_count == 2
        assert manager2.primary_version == 2

        # Old ciphertext still decrypts; new writes carry the raised version.
        assert manager2.decrypt(ciphertext, 1) == "test"
        new_ciphertext, new_version = manager2.encrypt("new-test")
        assert new_version == 2
        assert manager2.decrypt(new_ciphertext, new_version) == "new-test"

    def test_rotate_key(self) -> None:
        key1 = Fernet.generate_key().decode()
        key2 = Fernet.generate_key().decode()

        manager1 = KeyManager(key1, is_dev=False)
        old_ciphertext, old_version = manager1.encrypt("test")

        manager2 = KeyManager(f"{key2},{key1}", is_dev=False)
        new_ciphertext, new_version = manager2.rotate_key(old_ciphertext, old_version)

        assert new_version == 2
        assert manager2.decrypt(new_ciphertext, new_version) == "test"

        # Old manager does not hold key2 and cannot read the re-encrypted value.
        with pytest.raises(DecryptionError):
            manager1.decrypt(new_ciphertext, new_version)

    def test_wrong_key_fails_closed(self) -> None:
        manager1 = KeyManager(Fernet.generate_key().decode(), is_dev=False)
        manager2 = KeyManager(Fernet.generate_key().decode(), is_dev=False)
        ciphertext, version = manager1.encrypt("secret")
        with pytest.raises(DecryptionError):
            manager2.decrypt(ciphertext, version)


class TestStartup:
    """validate_startup enforces the plan §8.2 fail-fast rule."""

    def test_production_without_key_fails(self) -> None:
        with pytest.raises(CryptoConfigError):
            validate_startup(_settings(app_env="production", credentials_encryption_key=""))

    def test_production_with_key_installs_manager(self) -> None:
        key = Fernet.generate_key().decode()
        try:
            manager = validate_startup(
                _settings(app_env="production", credentials_encryption_key=key)
            )
            assert manager.key_count == 1
            ciphertext, version = manager.encrypt("abc")
            assert manager.decrypt(ciphertext, version) == "abc"
        finally:
            reset_crypto_cache()

    def test_development_without_key_uses_ephemeral(self) -> None:
        try:
            manager = validate_startup(
                _settings(app_env="development", credentials_encryption_key="")
            )
            assert manager.is_ephemeral
        finally:
            reset_crypto_cache()


class TestRedaction:
    """Secrets never reach audit diffs or logs."""

    def test_mask_secret(self) -> None:
        assert mask_secret("sk-live-123") == REDACTED
        assert mask_secret(None) == REDACTED

    def test_redact_key_fields_recurses(self) -> None:
        payload = {
            "label": "Primary",
            "api_key": "sk-live-123",
            "has_key": True,
            "last4": "0123",
            "nested": {"password": "hunter2", "retries": 5},
            "items": [{"Authorization": "Bearer abc"}, {"ok": "yes"}],
        }
        redacted = redact_key_fields(payload)
        assert redacted["label"] == "Primary"
        assert redacted["api_key"] == REDACTED
        assert redacted["has_key"] is True
        assert redacted["last4"] == "0123"
        assert redacted["nested"]["password"] == REDACTED
        assert redacted["nested"]["retries"] == 5
        assert redacted["items"][0]["Authorization"] == REDACTED
        assert redacted["items"][1]["ok"] == "yes"
        # Original mapping is untouched.
        assert payload["api_key"] == "sk-live-123"


class TestSecurityProperties:
    """Security-focused tests."""

    def test_ciphertext_different_each_time(self) -> None:
        manager = KeyManager(Fernet.generate_key().decode(), is_dev=False)
        ct1, _ = manager.encrypt("test")
        ct2, _ = manager.encrypt("test")
        assert ct1 != ct2
        assert manager.decrypt(ct1, 1) == "test"
        assert manager.decrypt(ct2, 1) == "test"

    def test_fingerprint_collision_resistance(self) -> None:
        fp1 = fingerprint("test-key-1")
        fp2 = fingerprint("test-key-2")
        assert fp1 != fp2
        assert fp1 == fingerprint("test-key-1")

    def test_plaintext_never_in_ciphertext(self) -> None:
        manager = KeyManager(Fernet.generate_key().decode(), is_dev=False)
        plaintext = "my-secret-api-key-12345"
        ciphertext, _ = manager.encrypt(plaintext)
        assert plaintext not in ciphertext
        assert "secret" not in ciphertext
        assert last4(plaintext) == "2345"
