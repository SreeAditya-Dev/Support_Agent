"""Repository for provider credentials with encrypted key storage (plan §8.2).

All key material is write-only: encryption happens before INSERT/UPDATE and
decryption only happens inside the resolver / rotation job. Responses are built
from :class:`ProviderCredential` metadata (``has_key``, ``last4``, ``status``,
``last_checked_at``) and never include ciphertext or plaintext.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import (
    DecryptionError,
    decrypt,
    encrypt,
    fingerprint,
    last4,
)
from app.domain.models import ProviderCredential


class CredentialRepository:
    """CRUD for provider credentials with encryption."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC)

    async def list_by_org(self, org_id: uuid.UUID) -> list[ProviderCredential]:
        """List all credentials for an org (keys remain encrypted)."""
        result = await self.db.execute(
            select(ProviderCredential)
            .where(ProviderCredential.org_id == org_id)
            .order_by(ProviderCredential.created_at.desc(), ProviderCredential.label)
        )
        return list(result.scalars().all())

    async def get_by_id(
        self, credential_id: uuid.UUID, org_id: uuid.UUID
    ) -> ProviderCredential | None:
        """Fetch one credential by ID, scoped to org."""
        result = await self.db.execute(
            select(ProviderCredential).where(
                ProviderCredential.id == credential_id,
                ProviderCredential.org_id == org_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_by_kind_label(
        self, org_id: uuid.UUID, kind: str, label: str
    ) -> ProviderCredential | None:
        """Fetch credential by org + kind + label (unique constraint)."""
        result = await self.db.execute(
            select(ProviderCredential).where(
                ProviderCredential.org_id == org_id,
                ProviderCredential.kind == kind,
                ProviderCredential.label == label,
            )
        )
        return result.scalar_one_or_none()

    def _apply_key(self, credential: ProviderCredential, api_key: str) -> None:
        ciphertext, key_version = encrypt(api_key)
        credential.api_key_ciphertext = ciphertext
        credential.api_key_last4 = last4(api_key)
        credential.api_key_fingerprint = fingerprint(api_key)
        credential.key_version = key_version

    def _clear_key(self, credential: ProviderCredential) -> None:
        credential.api_key_ciphertext = None
        credential.api_key_last4 = None
        credential.api_key_fingerprint = None
        credential.key_version = 1

    async def create(
        self,
        *,
        org_id: uuid.UUID,
        kind: str,
        label: str,
        base_url: str | None,
        api_key: str | None,
        extra: Mapping[str, Any] | None = None,
        created_by: uuid.UUID | None = None,
    ) -> ProviderCredential:
        """Create a new credential with an encrypted API key (if supplied)."""
        credential = ProviderCredential(
            org_id=org_id,
            kind=kind,
            label=label,
            base_url=base_url,
            extra=dict(extra or {}),
            status="unverified",
            created_by=created_by,
        )
        if api_key:
            self._apply_key(credential, api_key)
        else:
            endpoint = getattr(credential, "api_key_ciphertext", None)
            if endpoint is None:
                credential.api_key_ciphertext = None
                credential.api_key_last4 = None
                credential.api_key_fingerprint = None
                credential.key_version = 1

        self.db.add(credential)
        await self.db.flush()
        return credential

    async def update(
        self,
        credential: ProviderCredential,
        *,
        label: str | None = None,
        base_url: str | None = None,
        change_base_url: bool = False,
        api_key: str | None = None,
        extra: Mapping[str, Any] | None = None,
        change_extra: bool = False,
    ) -> ProviderCredential:
        """Apply PATCH semantics.

        * ``label`` / ``base_url``: ``None`` + ``change_* == False`` leaves the
          field unchanged; ``change_base_url=True`` stores ``base_url`` (which
          may be ``None`` to clear).
        * ``api_key``: ``None`` -> unchanged; ``""`` -> clear the key; any
          other string -> replace the encrypted key.
        * Replacing/clearing the key or changing the endpoint resets the
          verification status to ``unverified`` so a binding cannot be saved
          against an unverified endpoint.
        """
        endpoint_changed = False
        if label is not None:
            credential.label = label
        if change_base_url and base_url != credential.base_url:
            credential.base_url = base_url
            endpoint_changed = True
        if change_extra:
            credential.extra = dict(extra or {})
        if api_key is not None:
            if api_key == "":
                self._clear_key(credential)
            else:
                self._apply_key(credential, api_key)
            endpoint_changed = True
        if endpoint_changed:
            credential.status = "unverified"
            credential.last_checked_at = None
            credential.last_error = None
        credential.updated_at = self._now()
        await self.db.flush()
        return credential

    async def update_key(
        self,
        credential: ProviderCredential,
        api_key: str,
    ) -> None:
        """Replace (or clear, when empty) the API key."""
        await self.update(credential, api_key=api_key)

    async def update_status(
        self,
        credential: ProviderCredential,
        *,
        status: str,
        last_error: str | None = None,
    ) -> None:
        """Update verification status, timestamp and error message."""
        credential.status = status
        credential.last_checked_at = self._now()
        credential.last_error = last_error
        credential.updated_at = self._now()
        await self.db.flush()

    async def update_extra(
        self,
        credential: ProviderCredential,
        extra: Mapping[str, Any],
    ) -> None:
        """Update capability flags / provider-specific extras."""
        credential.extra = dict(extra)
        credential.updated_at = self._now()
        await self.db.flush()

    async def delete(self, credential: ProviderCredential) -> None:
        """Delete a credential (callers must check referencing bindings first)."""
        await self.db.delete(credential)
        await self.db.flush()

    async def decrypt_key(self, credential: ProviderCredential) -> str | None:
        """Decrypt the API key for a provider call; ``None`` when no key is stored."""
        if not credential.api_key_ciphertext:
            return None
        return decrypt(credential.api_key_ciphertext, credential.key_version)

    async def rotate_all_keys(self, org_id: uuid.UUID) -> int:
        """Re-encrypt every credential in the org under the current primary key.

        Returns the number of credentials re-encrypted. Raises
        :class:`DecryptionError` if a stored credential cannot be decrypted
        with any configured key (the transaction rolls back; nothing is lost).
        """
        credentials = await self.list_by_org(org_id)
        rotated = 0
        for cred in credentials:
            if not cred.api_key_ciphertext:
                continue
            try:
                plaintext = decrypt(cred.api_key_ciphertext, cred.key_version)
            except DecryptionError as exc:
                raise DecryptionError(
                    f"Credential {cred.id} could not be decrypted with the configured keys"
                ) from exc
            self._apply_key(cred, plaintext)
            cred.updated_at = self._now()
            rotated += 1
        await self.db.flush()
        return rotated
