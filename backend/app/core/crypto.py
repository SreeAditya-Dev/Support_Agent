"""Key encryption for provider credentials (plan §8.2).

Wraps :class:`cryptography.fernet.MultiFernet` with a dedicated key list read
from ``CREDENTIALS_ENCRYPTION_KEY`` (comma-separated urlsafe-base64 32-byte
keys). The **first** key encrypts; every key decrypts during rotation.

Never derived from ``secret_key``: rotating the JWT secret must not brick
stored provider credentials, and the development default is not a secret.

Startup behaviour
-----------------
* Non-development with no key -> :class:`CryptoConfigError` (refuse to start).
* Development with no key -> ephemeral in-memory key, loud warning, rows are
  tagged ``key_version = 0`` so the UI can say "not persistent across restarts".
* A credential write with no usable key fails closed (:class:`KeyUnavailableError`).

Key versions
------------
The primary key (first in the list) is version ``len(keys)``; older keys in the
list keep lower versions (they only decrypt). Prepending a new key therefore
raises the primary version (``[A]`` -> 1, ``[B, A]`` -> 2), so rotation can
identify rows still encrypted under the previous key. Ephemeral keys are
version ``0``.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Mapping
from typing import Any

from cryptography.fernet import Fernet, MultiFernet

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

REDACTED = "***"

# Substrings that mark a mapping key as key material. Matching is case-insensitive
# and intentionally broad: a false positive only redacts a harmless field, while a
# false negative leaks a credential into the audit log or an error message.
_SENSITIVE_KEY_TOKENS: tuple[str, ...] = (
    "api_key",
    "apikey",
    "secret",
    "password",
    "passwd",
    "token",
    "authorization",
    "private_key",
    "ciphertext",
)

_STARTUP_HELP = (
    "Generate one with: python -c \"from cryptography.fernet import Fernet; "
    "print(Fernet.generate_key().decode())\""
)


class CryptoError(Exception):
    """Base class for credential encryption failures."""


class CryptoConfigError(CryptoError):
    """Encryption key configuration is invalid or missing outside development."""


class KeyUnavailableError(CryptoError):
    """No usable key is available; writes must fail closed (HTTP 503)."""


class DecryptionError(CryptoError):
    """Stored ciphertext could not be decrypted with the configured keys."""


def generate_key() -> str:
    """Return a fresh urlsafe-base64 32-byte Fernet key."""
    return Fernet.generate_key().decode("ascii")


def fingerprint(plaintext: str) -> str:
    """Stable SHA-256 fingerprint of a secret ("did the key change" checks)."""
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def last4(plaintext: str) -> str:
    """Last four characters for display; short secrets are shown in full."""
    return plaintext[-4:] if len(plaintext) >= 4 else plaintext


def mask_secret(value: object = None) -> str:
    """Replace any secret value with the redaction marker."""
    return REDACTED


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    if lowered in {"has_key", "last4"}:
        return False
    return any(token in lowered for token in _SENSITIVE_KEY_TOKENS)


_URL_SECRET = re.compile(
    r"(?i)([?&](?:key|api[_-]?key|access[_-]?token|token|signature)=)[^&\s'\"]+"
)
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")


def scrub_secrets(text: str, *secrets: str | None) -> str:
    """Remove credentials from free text before it is shown, logged or stored.

    ``httpx`` puts the full request URL in its exception text, so a provider that takes its key
    as a query parameter (``?key=...``) leaks it the moment an error is displayed. This masks
    the exact secrets passed in, ``key=``/``token=`` style query values, and bearer tokens.
    """
    for secret in secrets:
        if secret and len(secret) >= 4:
            text = text.replace(secret, REDACTED)
    text = _URL_SECRET.sub(rf"\1{REDACTED}", text)
    return _BEARER.sub(rf"\1 {REDACTED}", text)


def redact_key_fields(value: Any) -> Any:
    """Recursively copy a mapping/list replacing sensitive fields with ``***``.

    Used for audit diffs and structured log extras. Plain strings are returned
    unchanged: callers must pass a mapping built from known field names.
    """
    if isinstance(value, Mapping):
        return {
            key: (REDACTED if _is_sensitive_key(str(key)) else redact_key_fields(item))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_key_fields(item) for item in value]
    return value


class KeyManager:
    """Multi-key Fernet wrapper with an explicit primary key version."""

    def __init__(self, key_string: str | None, *, is_dev: bool = False) -> None:
        self._is_dev = is_dev
        self._ephemeral = False
        self._keys: list[bytes] = []

        raw_parts = [part.strip() for part in (key_string or "").split(",") if part.strip()]
        if raw_parts:
            self._keys = [self._parse_key(part) for part in raw_parts]
        elif is_dev:
            self._keys = [Fernet.generate_key()]
            self._ephemeral = True
            logger.warning(
                "CREDENTIALS_ENCRYPTION_KEY is not set; using an ephemeral in-memory key "
                "(key_version=0). Provider credentials written now will not survive a "
                "restart. Set CREDENTIALS_ENCRYPTION_KEY (urlsafe-base64 32-byte key)."
            )
        else:
            raise CryptoConfigError(
                "CREDENTIALS_ENCRYPTION_KEY is required outside development; refusing "
                f"to start. {_STARTUP_HELP}"
            )

        self._fernet = MultiFernet([Fernet(key) for key in self._keys])

    @staticmethod
    def _parse_key(raw: str) -> bytes:
        try:
            key = raw.encode("ascii")
            Fernet(key)
        except Exception as exc:
            raise CryptoConfigError(
                "CREDENTIALS_ENCRYPTION_KEY contains an invalid key (each comma-separated "
                f"entry must be a urlsafe-base64 32-byte key): {exc}"
            ) from exc
        return key

    @property
    def is_ephemeral(self) -> bool:
        return self._ephemeral

    @property
    def key_count(self) -> int:
        return len(self._keys)

    @property
    def primary_version(self) -> int:
        """Version written for new ciphertexts: 0 ephemeral, else len(keys)."""
        return 0 if self._ephemeral else len(self._keys)

    def encrypt(self, plaintext: str) -> tuple[str, int]:
        """Encrypt under the primary key -> ``(ciphertext, key_version)``."""
        if not plaintext:
            raise ValueError("Cannot encrypt empty plaintext")
        token = self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")
        return token, self.primary_version

    def decrypt(self, ciphertext: str, key_version: int) -> str:
        """Decrypt with any configured key (primary first, then older keys)."""
        if not ciphertext:
            raise DecryptionError("Cannot decrypt empty ciphertext")
        if key_version == 0 and not self._ephemeral:
            raise DecryptionError(
                "Credential was encrypted with an ephemeral development key "
                "(key_version=0) that is no longer available; re-enter the credential"
            )
        try:
            return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
        except Exception as exc:
            raise DecryptionError("Stored credential could not be decrypted") from exc

    def rotate_key(self, ciphertext: str, key_version: int) -> tuple[str, int]:
        """Decrypt with any key and re-encrypt under the current primary key."""
        return self.encrypt(self.decrypt(ciphertext, key_version))


# --------------------------------------------------------------------------- #
# module-level manager + plan API
# --------------------------------------------------------------------------- #
_key_manager: KeyManager | None = None


def validate_startup(settings: Settings | None = None) -> KeyManager:
    """Validate key configuration once at application startup.

    Raises :class:`CryptoConfigError` outside development when the key is
    missing or malformed. In development without a key, installs the ephemeral
    key manager with a loud warning.
    """
    global _key_manager
    settings = settings or get_settings()
    key_string = (settings.credentials_encryption_key or "").strip()
    if not key_string and not settings.is_dev:
        raise CryptoConfigError(
            "CREDENTIALS_ENCRYPTION_KEY is required outside development; refusing to "
            f"start. {_STARTUP_HELP}"
        )
    _key_manager = KeyManager(key_string or None, is_dev=settings.is_dev)
    return _key_manager


def get_key_manager() -> KeyManager:
    """Return the process-wide key manager, building it from settings on demand."""
    global _key_manager
    if _key_manager is None:
        settings = get_settings()
        key_string = (settings.credentials_encryption_key or "").strip()
        if not key_string and not settings.is_dev:
            raise KeyUnavailableError(
                "CREDENTIALS_ENCRYPTION_KEY is not configured; credential writes are "
                "disabled until a key is provided"
            )
        _key_manager = KeyManager(key_string or None, is_dev=settings.is_dev)
    return _key_manager


def reset_crypto_cache(manager: KeyManager | None = None) -> None:
    """Drop the cached manager (tests, key rotation, config reload)."""
    global _key_manager
    _key_manager = manager


def encrypt(plaintext: str) -> tuple[str, int]:
    """Encrypt ``plaintext`` under the primary key -> ``(ciphertext, key_version)``."""
    return get_key_manager().encrypt(plaintext)


def decrypt(ciphertext: str, key_version: int) -> str:
    """Decrypt a stored ciphertext using any configured key."""
    return get_key_manager().decrypt(ciphertext, key_version)


def rotate_key(ciphertext: str, key_version: int) -> tuple[str, int]:
    """Re-encrypt a stored ciphertext under the current primary key."""
    return get_key_manager().rotate_key(ciphertext, key_version)
