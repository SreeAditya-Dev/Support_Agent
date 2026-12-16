"""Tests for cryptographic key management (Phase 3).

Covers encryption/decryption, rotation, ephemeral keys, and error handling.
"""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet

from app.core.crypto import KeyManager, decrypt, encrypt, fingerprint, get_key_manager


class TestKeyManager:
    """Unit tests for KeyManager."""

    def test_encrypt_decrypt_round_trip(self) -> None:
        """Encrypt and decrypt should return the original plaintext."""
        key = Fernet.generate_key().decode()
        manager = KeyManager(key, is_dev=False)

        plaintext = "sk-test-1234567890abcdef"
        encrypted = manager.encrypt(plaintext)

        assert encrypted.ciphertext != plaintext
        assert encrypted.last4 == "cdef"
        assert encrypted.key_version == 1
        assert len(encrypted.fingerprint) == 64  # SHA-256 hex

        decrypted = manager.decrypt(encrypted.ciphertext, encrypted.key_version)
        assert decrypted == plaintext

    def test_fingerprint_stable(self) -> None:
        """Fingerprint should be deterministic."""
        plaintext = "test-key-123"
        fp1 = fingerprint(plaintext)
        fp2 = fingerprint(plaintext)
        assert fp1 == fp2
        assert len(fp1) == 64

    def test_ephemeral_key_in_dev(self) -> None:
        """Development mode with no key should generate ephemeral key."""
        manager = KeyManager(None, is_dev=True)
        assert manager.is_ephemeral

        # Can encrypt/decrypt within the same instance
        encrypted = manager.encrypt("test")
        assert encrypted.key_version == 0
        decrypted = manager.decrypt(encrypted.ciphertext, 0)
        assert decrypted == "test"

    def test_ephemeral_key_lost_on_restart(self) -> None:
        """Ephemeral key (version 0) cannot be decrypted by a new instance."""
        manager1 = KeyManager(None, is_dev=True)
        encrypted = manager1.encrypt("test")
        assert encrypted.key_version == 0

        # New instance (simulates restart) - will fail because different ephemeral key
        manager2 = KeyManager(None, is_dev=True)
        with pytest.raises(ValueError, match="Decryption failed"):
            manager2.decrypt(encrypted.ciphertext, 0)

    def test_no_key_in_production_fails(self) -> None:
        """Production with no key should refuse to start."""
        with pytest.raises(RuntimeError, match="CREDENTIALS_ENCRYPTION_KEY is required"):
            KeyManager(None, is_dev=False)

    def test_empty_plaintext_rejected(self) -> None:
        """Cannot encrypt empty string."""
        key = Fernet.generate_key().decode()
        manager = KeyManager(key, is_dev=False)

        with pytest.raises(ValueError, match="Cannot encrypt empty plaintext"):
            manager.encrypt("")

    def test_empty_ciphertext_rejected(self) -> None:
        """Cannot decrypt empty string."""
        key = Fernet.generate_key().decode()
        manager = KeyManager(key, is_dev=False)

        with pytest.raises(ValueError, match="Cannot decrypt empty ciphertext"):
            manager.decrypt("", 1)

    def test_invalid_ciphertext(self) -> None:
        """Invalid ciphertext should fail to decrypt."""
        key = Fernet.generate_key().decode()
        manager = KeyManager(key, is_dev=False)

        with pytest.raises(ValueError, match="Decryption failed"):
            manager.decrypt("not-a-valid-token", 1)

    def test_multi_key_rotation(self) -> None:
        """Multi-key setup should decrypt with any key, encrypt with primary."""
        key1 = Fernet.generate_key().decode()
        key2 = Fernet.generate_key().decode()

        # Encrypt with key1 only
        manager1 = KeyManager(key1, is_dev=False)
        encrypted = manager1.encrypt("test")
        assert encrypted.key_version == 1

        # Manager with both keys (key2 primary, key1 secondary)
        manager2 = KeyManager(f"{key2},{key1}", is_dev=False)
        assert manager2.key_count == 2

        # Can still decrypt old ciphertext
        decrypted = manager2.decrypt(encrypted.ciphertext, 1)
        assert decrypted == "test"

        # New encryptions use key2 (still version 1 since we're not tracking per-key version)
        new_encrypted = manager2.encrypt("new-test")
        assert new_encrypted.key_version == 1

    def test_rotate_key(self) -> None:
        """Rotate key should decrypt with old, re-encrypt with new."""
        key1 = Fernet.generate_key().decode()
        key2 = Fernet.generate_key().decode()

        manager1 = KeyManager(key1, is_dev=False)
        encrypted_old = manager1.encrypt("test")

        manager2 = KeyManager(f"{key2},{key1}", is_dev=False)
        encrypted_new = manager2.rotate_key(encrypted_old.ciphertext, encrypted_old.key_version)

        # Can decrypt with new manager
        assert manager2.decrypt(encrypted_new.ciphertext, encrypted_new.key_version) == "test"

        # Cannot decrypt with old manager (key2 not present)
        with pytest.raises(ValueError, match="Decryption failed"):
            manager1.decrypt(encrypted_new.ciphertext, encrypted_new.key_version)

    def test_last4_extraction(self) -> None:
        """Last4 should handle short keys."""
        key = Fernet.generate_key().decode()
        manager = KeyManager(key, is_dev=False)

        # Normal case
        enc1 = manager.encrypt("sk-1234567890")
        assert enc1.last4 == "7890"

        # Short key
        enc2 = manager.encrypt("ab")
        assert enc2.last4 == "ab"

        # Exactly 4 chars
        enc3 = manager.encrypt("test")
        assert enc3.last4 == "test"


class TestGlobalInstance:
    """Tests for the global get_key_manager() instance."""

    def test_global_instance_cached(self) -> None:
        """get_key_manager() should return the same instance."""
        # Clear the global
        import app.core.crypto as crypto_module

        crypto_module._key_manager = None

        with patch.dict(os.environ, {"CREDENTIALS_ENCRYPTION_KEY": Fernet.generate_key().decode()}):
            manager1 = get_key_manager()
            manager2 = get_key_manager()
            assert manager1 is manager2

    def test_module_level_functions(self) -> None:
        """Module-level encrypt/decrypt should use the global manager."""
        key = Fernet.generate_key().decode()

        # Clear and reinitialize
        import app.core.crypto as crypto_module

        crypto_module._key_manager = None

        with patch.dict(os.environ, {"CREDENTIALS_ENCRYPTION_KEY": key, "ENVIRONMENT": "production"}):
            encrypted = encrypt("test-plaintext")
            assert encrypted.key_version == 1
            assert encrypted.last4 == "text"

            decrypted = decrypt(encrypted.ciphertext, encrypted.key_version)
            assert decrypted == "test-plaintext"


class TestSecurityProperties:
    """Security-focused tests."""

    def test_ciphertext_different_each_time(self) -> None:
        """Same plaintext should produce different ciphertext (IV randomness)."""
        key = Fernet.generate_key().decode()
        manager = KeyManager(key, is_dev=False)

        enc1 = manager.encrypt("test")
        enc2 = manager.encrypt("test")

        # Ciphertext differs
        assert enc1.ciphertext != enc2.ciphertext

        # But both decrypt to the same plaintext
        assert manager.decrypt(enc1.ciphertext, 1) == "test"
        assert manager.decrypt(enc2.ciphertext, 1) == "test"

    def test_fingerprint_collision_resistance(self) -> None:
        """Different plaintexts should have different fingerprints."""
        fp1 = fingerprint("test-key-1")
        fp2 = fingerprint("test-key-2")
        fp3 = fingerprint("test-key-1")  # Same as fp1

        assert fp1 != fp2
        assert fp1 == fp3

    def test_plaintext_never_in_encrypted_data(self) -> None:
        """Encrypted data should not contain plaintext substring."""
        key = Fernet.generate_key().decode()
        manager = KeyManager(key, is_dev=False)

        plaintext = "my-secret-api-key-12345"
        encrypted = manager.encrypt(plaintext)

        # Plaintext not in ciphertext (except last4)
        assert plaintext not in encrypted.ciphertext
        assert "secret" not in encrypted.ciphertext
        assert "2345" == encrypted.last4  # Last 4 characters
