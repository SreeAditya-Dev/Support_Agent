"""Repository for provider credentials with encrypted key storage.

All key material is write-only: encryption happens before INSERT/UPDATE,
decryption only when calling the provider. GET responses never expose the key.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import EncryptedData, decrypt, encrypt
from app.domain.models import ProviderCredential

if TYPE_CHECKING:
    from collections.abc import Sequence


class CredentialRepository:
    """CRUD for provider credentials with encryption."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list_by_org(self, org_id: uuid.UUID) -> Sequence[ProviderCredential]:
        """List all credentials for an org (keys remain encrypted)."""
        result = await self.db.execute(
            select(ProviderCredential)
            .where(ProviderCredential.org_id == org_id)
            .order_by(ProviderCredential.created_at.desc())
        )
        return result.scalars().all()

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

    async def create(
        self,
        *,
        org_id: uuid.UUID,
        kind: str,
        label: str,
        base_url: str | None,
        api_key: str | None,
        extra: dict[str, object] | None = None,
        created_by: uuid.UUID | None = None,
    ) -> ProviderCredential:
        """Create a new credential with encrypted API key.

        Args:
            org_id: Organization ID
            kind: Provider kind (google, anthropic, openai, etc.)
            label: User-visible label (unique per org+kind)
            base_url: Custom endpoint (required for openai_compatible)
            api_key: Plaintext API key (encrypted before storage)
            extra: Provider-specific flags and configuration
            created_by: User who created this credential

        Returns:
            Created credential (api_key_ciphertext is set, plaintext is gone)
        """
        # Encrypt the key if provided
        encrypted: EncryptedData | None = None
        if api_key:
            encrypted = encrypt(api_key)

        credential = ProviderCredential(
            org_id=org_id,
            kind=kind,
            label=label,
            base_url=base_url,
            api_key_ciphertext=encrypted.ciphertext if encrypted else None,
            api_key_last4=encrypted.last4 if encrypted else None,
            api_key_fingerprint=encrypted.fingerprint if encrypted else None,
            key_version=encrypted.key_version if encrypted else 1,
            extra=extra or {},
            status="unverified",
            created_by=created_by,
        )

        self.db.add(credential)
        await self.db.flush()
        return credential

    async def update_key(
        self,
        credential: ProviderCredential,
        api_key: str,
    ) -> None:
        """Replace the API key with a new encrypted value.

        Args:
            credential: Credential to update (must be managed by this session)
            api_key: New plaintext API key
        """
        encrypted = encrypt(api_key)
        credential.api_key_ciphertext = encrypted.ciphertext
        credential.api_key_last4 = encrypted.last4
        credential.api_key_fingerprint = encrypted.fingerprint
        credential.key_version = encrypted.key_version
        credential.updated_at = datetime.now(UTC)
        await self.db.flush()

    async def update_status(
        self,
        credential: ProviderCredential,
        *,
        status: str,
        last_error: str | None = None,
    ) -> None:
        """Update verification status and error message.

        Args:
            credential: Credential to update
            status: New status (unverified, ok, error, disabled)
            last_error: Error message if status is 'error'
        """
        credential.status = status
        credential.last_checked_at = datetime.now(UTC)
        credential.last_error = last_error
        credential.updated_at = datetime.now(UTC)
        await self.db.flush()

    async def update_extra(
        self,
        credential: ProviderCredential,
        extra: dict[str, object],
    ) -> None:
        """Update extra configuration (discovered capabilities, Azure settings, etc.)."""
        credential.extra = extra
        credential.updated_at = datetime.now(UTC)
        await self.db.flush()

    async def delete(self, credential: ProviderCredential) -> None:
        """Delete a credential.

        Raises:
            IntegrityError: If a model binding still references this credential
                (ON DELETE RESTRICT)
        """
        await self.db.delete(credential)
        await self.db.flush()

    async def decrypt_key(self, credential: ProviderCredential) -> str | None:
        """Decrypt the API key for use in provider calls.

        Returns:
            Plaintext API key, or None if no key is stored

        Raises:
            ValueError: If decryption fails (wrong key, corrupted data, ephemeral key lost)
        """
        if not credential.api_key_ciphertext:
            return None
        return decrypt(credential.api_key_ciphertext, credential.key_version)

    async def rotate_all_keys(self, org_id: uuid.UUID) -> int:
        """Re-encrypt every credential under the new primary key.

        Returns:
            Number of credentials re-encrypted

        Note:
            This is called by POST /admin/providers/rotate-keys after the
            CREDENTIALS_ENCRYPTION_KEY env var is updated with a new primary key.
        """
        credentials = await self.list_by_org(org_id)
        rotated = 0

        for cred in credentials:
            if not cred.api_key_ciphertext:
                continue

            # Decrypt with any old key, re-encrypt with the primary
            plaintext = await self.decrypt_key(cred)
            if plaintext:
                await self.update_key(cred, plaintext)
                rotated += 1

        return rotated
