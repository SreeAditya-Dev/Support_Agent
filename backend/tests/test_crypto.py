"""Tests for cryptography module (Phase 3)."""

import os
from unittest.mock import patch

import pytest

from app.core.crypto import KeyManager, decrypt, encrypt, fingerprint, get_key_manager


class TestKeyManager:
    """Test KeyManager initialization and key validation."""

    def test_valid_key_initialization(self) -> None:
        """Should accept a valid base64 Fernet key."""
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        manager = KeyManager(key, is_dev=False)
        assert manager.key_count == 1
        assert not manager.is_ephemeral

    def test_multiple_keys_comma_separated(self) -> None:
        """Should parse and validate multiple keys."""
        from cryptography.fernet import Fernet

        key1 = Fernet.generate_key().decode()
        key2 = Fernet.generate_key().decode()
        manager = KeyManager(f"{key1},{key2}", is_dev=False)
        assert manager.key_count == 2

    def test_production_requires_key(self) -> None:
        """Should refuse to start in production without a key."""
        with pytest.raises(RuntimeError, match="CREDENTIALS_ENCRYPTION_KEY is required"):
            KeyManager(None, is_dev=False)

    def test_dev_generates_ephemeral_key(self) -> None:
        """Should generate ephemeral key in development with no env var."""
        manager = KeyManager(None, is_dev=True)
        assert manager.is_ephemeral
        assert manager.key_count == 1

    def test_invalid_key_format_rejected(self) -> None:
        """Should reject malformed keys."""
        with pytest.raises(ValueError, match="Invalid key format"):
            KeyManager("not-a-valid-key", is_dev=False)


class TestEncryptionDecryption:
    """Test encryption and decryption round-trip."""

    def test_encrypt_decrypt_round_trip(self) -> None:
        """Should encrypt and decrypt plaintext."""
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        manager = KeyManager(key, is_dev=False)

        plaintext = "sk-test-1234567890abcdefghij"
        encrypted = manager.encrypt(plaintext)

        assert encrypted.ciphertext != plaintext
        assert encrypted.key_version == 1
        assert encrypted.last4 == "ghij"
        assert encrypted.fingerprint  # SHA-256 hash

        decrypted = manager.decrypt(encrypted.ciphertext, encrypted.key_version)
        assert decrypted == plaintext

    def test_ephemeral_key_version_zero(self) -> None:
        """Ephemeral keys should use key_version = 0."""
        manager = KeyManager(None, is_dev=True)
        encrypted = manager.encrypt("test-secret")
        assert encrypted.key_version == 0

    def test_decrypt_with_multiple_keys(self) -> None:
        """Should decrypt with any configured key (rotation support)."""
        from cryptography.fernet import Fernet

        key1 = Fernet.generate_key().decode()
        key2 = Fernet.generate_key().decode()

        # Encrypt with key1 only
        manager1 = KeyManager(key1, is_dev=False)
        encrypted = manager1.encrypt("secret")

        # Decrypt with key2,key1 (key2 is primary, key1 still works)
        manager2 = KeyManager(f"{key2},{key1}", is_dev=False)
        decrypted = manager2.decrypt(encrypted.ciphertext, encrypted.key_version)
        assert decrypted == "secret"

    def test_cannot_decrypt_ephemeral_after_restart(self) -> None:
        """Should fail to decrypt ephemeral keys after restart."""
        from cryptography.fernet import Fernet

        # Simulate a restart: ephemeral key lost
        manager_ephemeral = KeyManager(None, is_dev=True)
        encrypted = manager_ephemeral.encrypt("secret")

        # New instance with a real key (not ephemeral)
        manager_persistent = KeyManager(Fernet.generate_key().decode(), is_dev=False)
        with pytest.raises(ValueError, match="ephemeral key.*no longer available"):
            manager_persistent.decrypt(encrypted.ciphertext, encrypted.key_version)

    def test_empty_plaintext_rejected(self) -> None:
        """Should reject empty plaintext."""
        from cryptography.fernet import Fernet

        manager = KeyManager(Fernet.generate_key().decode(), is_dev=False)
        with pytest.raises(ValueError, match="Cannot encrypt empty plaintext"):
            manager.encrypt("")

    def test_invalid_ciphertext_rejected(self) -> None:
        """Should raise ValueError on invalid ciphertext."""
        from cryptography.fernet import Fernet

        manager = KeyManager(Fernet.generate_key().decode(), is_dev=False)
        with pytest.raises(ValueError, match="Decryption failed"):
            manager.decrypt("not-a-valid-token", 1)


class TestKeyRotation:
    """Test key rotation workflow."""

    def test_rotate_key_re_encrypts(self) -> None:
        """rotate_key should decrypt with old key and encrypt with new primary."""
        from cryptography.fernet import Fernet

        key1 = Fernet.generate_key().decode()
        key2 = Fernet.generate_key().decode()

        # Encrypt with key1
        manager1 = KeyManager(key1, is_dev=False)
        old_encrypted = manager1.encrypt("secret")

        # Rotate: key2 is now primary, key1 still decrypts
        manager2 = KeyManager(f"{key2},{key1}", is_dev=False)
        new_encrypted = manager2.rotate_key(old_encrypted.ciphertext, old_encrypted.key_version)

        # New ciphertext is different (re-encrypted)
        assert new_encrypted.ciphertext != old_encrypted.ciphertext
        assert new_encrypted.key_version == 1

        # Can decrypt with key2 only (key1 no longer needed)
        manager3 = KeyManager(key2, is_dev=False)
        decrypted = manager3.decrypt(new_encrypted.ciphertext, new_encrypted.key_version)
        assert decrypted == "secret"


class TestFingerprint:
    """Test fingerprint generation."""

    def test_fingerprint_stable(self) -> None:
        """Same plaintext should produce same fingerprint."""
        fp1 = fingerprint("test-key")
        fp2 = fingerprint("test-key")
        assert fp1 == fp2

    def test_fingerprint_different_for_different_plaintext(self) -> None:
        """Different plaintext should produce different fingerprints."""
        fp1 = fingerprint("key-1")
        fp2 = fingerprint("key-2")
        assert fp1 != fp2


class TestGlobalInstance:
    """Test get_key_manager() singleton."""

    def test_get_key_manager_reads_env(self) -> None:
        """Should initialize from CREDENTIALS_ENCRYPTION_KEY env var."""
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        with patch.dict(os.environ, {"CREDENTIALS_ENCRYPTION_KEY": key, "ENVIRONMENT": "production"}):
            # Clear cached instance
            import app.core.crypto
            app.core.crypto._key_manager = None

            manager = get_key_manager()
            assert not manager.is_ephemeral
            assert manager.key_count == 1

    def test_module_level_encrypt_decrypt(self) -> None:
        """Module-level functions should use global manager."""
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        with patch.dict(os.environ, {"CREDENTIALS_ENCRYPTION_KEY": key}):
            # Clear cached instance
            import app.core.crypto
            app.core.crypto._key_manager = None

            plaintext = "test-secret-123"
            encrypted = encrypt(plaintext)
            decrypted = decrypt(encrypted.ciphertext, encrypted.key_version)
            assert decrypted == plaintext


class TestLast4Display:
    """Test last4 extraction for display."""

    def test_last4_normal_key(self) -> None:
        """Should extract last 4 characters."""
        from cryptography.fernet import Fernet

        manager = KeyManager(Fernet.generate_key().decode(), is_dev=False)
        encrypted = manager.encrypt("sk-1234567890")
        assert encrypted.last4 == "7890"

    def test_last4_short_key(self) -> None:
        """Should handle keys shorter than 4 chars."""
        from cryptography.fernet import Fernet

        manager = KeyManager(Fernet.generate_key().decode(), is_dev=False)
        encrypted = manager.encrypt("ab")
        assert encrypted.last4 == "ab"
