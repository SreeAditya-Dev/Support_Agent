"""Key encryption for provider credentials.

Uses Fernet (AES-128-CBC + HMAC-SHA256) with multi-key support for rotation.
Keys are sourced from CREDENTIALS_ENCRYPTION_KEY (comma-separated urlsafe-base64 32-byte keys).
The first key encrypts; all keys decrypt.

Non-development with no key → refuse to start.
Development with no key → ephemeral in-memory key (key_version = 0, lost on restart).
"""

from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass

from cryptography.fernet import Fernet, MultiFernet

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class EncryptedData:
    """Result of encryption."""

    ciphertext: str
    key_version: int
    fingerprint: str
    last4: str


class KeyManager:
    """Manages encryption keys with rotation support."""

    def __init__(self, key_string: str | None, is_dev: bool = False) -> None:
        """Initialize with comma-separated urlsafe-base64 keys.

        Args:
            key_string: Comma-separated base64 keys, or None
            is_dev: If True and key_string is None, generate ephemeral key
        """
        self._is_dev = is_dev
        self._ephemeral = False

        if not key_string:
            if not is_dev:
                msg = (
                    "CREDENTIALS_ENCRYPTION_KEY is required in production. "
                    "Generate with: python -c 'from cryptography.fernet import Fernet; "
                    "print(Fernet.generate_key().decode())'"
                )
                raise RuntimeError(msg)

            # Development: ephemeral in-memory key (key_version = 0)
            self._keys = [Fernet.generate_key()]
            self._ephemeral = True
            logger.warning(
                "⚠ Using ephemeral encryption key (key_version=0). "
                "Keys will be lost on restart. Set CREDENTIALS_ENCRYPTION_KEY in production."
            )
        else:
            # Parse comma-separated keys
            raw_keys = [k.strip() for k in key_string.split(",")]
            self._keys = [self._validate_key(k) for k in raw_keys]
            if not self._keys:
                msg = "CREDENTIALS_ENCRYPTION_KEY must contain at least one key"
                raise ValueError(msg)

        self._fernet = MultiFernet([Fernet(k) for k in self._keys])

    @staticmethod
    def _validate_key(key_str: str) -> bytes:
        """Validate and decode a base64 key."""
        try:
            key = key_str.encode() if isinstance(key_str, str) else key_str
            # Fernet.new validates the key format and length (32 bytes)
            Fernet(key)
            return key
        except Exception as exc:
            msg = f"Invalid key format (must be urlsafe-base64 32-byte): {exc}"
            raise ValueError(msg) from exc

    def encrypt(self, plaintext: str) -> EncryptedData:
        """Encrypt plaintext and return all metadata."""
        if not plaintext:
            msg = "Cannot encrypt empty plaintext"
            raise ValueError(msg)

        plaintext_bytes = plaintext.encode("utf-8")
        ciphertext_bytes = self._fernet.encrypt(plaintext_bytes)
        ciphertext = ciphertext_bytes.decode("utf-8")

        # Key version: 0 = ephemeral, 1+ = persistent keys (1-indexed)
        key_version = 0 if self._ephemeral else 1

        # Fingerprint: SHA-256 of plaintext (for "did the key change" checks)
        fingerprint = hashlib.sha256(plaintext_bytes).hexdigest()

        # Last 4 characters for display
        last4 = plaintext[-4:] if len(plaintext) >= 4 else plaintext

        return EncryptedData(
            ciphertext=ciphertext,
            key_version=key_version,
            fingerprint=fingerprint,
            last4=last4,
        )

    def decrypt(self, ciphertext: str, key_version: int) -> str:
        """Decrypt ciphertext with any configured key.

        Args:
            ciphertext: Fernet token
            key_version: Version used to encrypt (0 = ephemeral, 1+ = persistent)

        Returns:
            Decrypted plaintext

        Raises:
            ValueError: If ciphertext is invalid or no key can decrypt
        """
        if not ciphertext:
            msg = "Cannot decrypt empty ciphertext"
            raise ValueError(msg)

        # Ephemeral keys (version 0) cannot survive a restart
        if key_version == 0 and not self._ephemeral:
            msg = (
                "Credential was encrypted with an ephemeral key (key_version=0) "
                "which is no longer available. Re-enter the credential."
            )
            raise ValueError(msg)

        try:
            ciphertext_bytes = ciphertext.encode("utf-8")
            plaintext_bytes = self._fernet.decrypt(ciphertext_bytes)
            return plaintext_bytes.decode("utf-8")
        except Exception as exc:
            msg = f"Decryption failed: {exc}"
            raise ValueError(msg) from exc

    def rotate_key(self, old_ciphertext: str, old_version: int) -> EncryptedData:
        """Decrypt with any key and re-encrypt with the primary key.

        Args:
            old_ciphertext: Existing ciphertext
            old_version: Existing key version

        Returns:
            New encrypted data with updated key_version
        """
        plaintext = self.decrypt(old_ciphertext, old_version)
        return self.encrypt(plaintext)

    @property
    def is_ephemeral(self) -> bool:
        """True if using an in-memory key that will be lost on restart."""
        return self._ephemeral

    @property
    def key_count(self) -> int:
        """Number of keys configured (for rotation monitoring)."""
        return len(self._keys)


# Global instance, initialized on first import
_key_manager: KeyManager | None = None


def get_key_manager() -> KeyManager:
    """Get or create the global KeyManager.

    Reads CREDENTIALS_ENCRYPTION_KEY from environment.
    Safe to call multiple times; always returns the same instance.
    """
    global _key_manager
    if _key_manager is None:
        key_string = os.getenv("CREDENTIALS_ENCRYPTION_KEY")
        is_dev = os.getenv("ENVIRONMENT", "development") == "development"
        _key_manager = KeyManager(key_string, is_dev=is_dev)
    return _key_manager


def encrypt(plaintext: str) -> EncryptedData:
    """Encrypt plaintext with the primary key.

    Returns:
        Encrypted data with ciphertext, key_version, fingerprint, last4

    Raises:
        RuntimeError: If no encryption key is configured in production
        ValueError: If plaintext is empty
    """
    return get_key_manager().encrypt(plaintext)


def decrypt(ciphertext: str, key_version: int) -> str:
    """Decrypt ciphertext with any configured key.

    Args:
        ciphertext: Fernet token
        key_version: Version used to encrypt

    Returns:
        Decrypted plaintext

    Raises:
        ValueError: If decryption fails or ephemeral key is missing
    """
    return get_key_manager().decrypt(ciphertext, key_version)


def fingerprint(plaintext: str) -> str:
    """Generate SHA-256 fingerprint of plaintext.

    Used for "did the key change" detection without storing plaintext.
    """
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()
