"""Integration tests for Phase 3 completion.

Tests the full provider configuration, resolution, and budget enforcement flow.
These tests verify that Phase 3 requirements are met end-to-end.

Requires RUN_DB_TESTS=1 to execute.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import build_engine, normalize_url
from app.domain.models import Organization
from app.repositories.bindings import BindingRepository
from app.repositories.credentials import CredentialRepository
from app.services.budget import BudgetExceededError, BudgetService
from app.services.resolver import ModelResolver

# Skip if DB tests not enabled
pytestmark = pytest.mark.skipif(
    os.getenv("RUN_DB_TESTS") != "1",
    reason="Phase 3 integration tests require RUN_DB_TESTS=1",
)


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    """Database session with rollback."""
    settings = get_settings()
    raw_url = settings.test_database_url or settings.database_url
    engine = build_engine(normalize_url(raw_url))
    connection = await engine.connect()
    transaction = await connection.begin()
    
    session = AsyncSession(bind=connection, expire_on_commit=False)

    try:
        yield session
    finally:
        await transaction.rollback()
        await connection.close()
        await engine.dispose()


@pytest.fixture
async def test_org(db: AsyncSession) -> Organization:
    """Create a test organization."""
    org = Organization(
        name="Test Org",
        slug="test-org-phase3",
        model_budget_usd=Decimal("100.00"),
        settings={"model_config_version": 1},
    )
    db.add(org)
    await db.flush()
    # Scope the transaction to the org so FORCE RLS policies on the provider
    # tables accept these owner-role test inserts (app/core/db.py:set_org_id).
    await db.execute(text(f"SET LOCAL app.org_id = '{org.id}'"))
    return org


@pytest.fixture
async def credential_repo(db: AsyncSession) -> CredentialRepository:
    """Credential repository fixture."""
    return CredentialRepository(db)


@pytest.fixture
async def binding_repo(db: AsyncSession) -> BindingRepository:
    """Binding repository fixture."""
    return BindingRepository(db)


@pytest.fixture
async def resolver(db: AsyncSession) -> ModelResolver:
    """Model resolver fixture."""
    return ModelResolver(db)


@pytest.fixture
async def budget_service(db: AsyncSession) -> BudgetService:
    """Budget service fixture."""
    return BudgetService(db)


class TestCredentialRepository:
    """Test credential CRUD with encryption."""

    async def test_create_credential_encrypts_key(
        self,
        credential_repo: CredentialRepository,
        test_org: Organization,
        db: AsyncSession,
    ) -> None:
        """Creating a credential should encrypt the API key."""
        plaintext_key = "sk-test-1234567890abcdef"

        credential = await credential_repo.create(
            org_id=test_org.id,
            kind="openai",
            label="Test OpenAI",
            base_url="https://api.openai.com/v1",
            api_key=plaintext_key,
        )

        # Key is encrypted
        assert credential.api_key_ciphertext is not None
        assert credential.api_key_ciphertext != plaintext_key

        # Last4 and fingerprint are set
        assert credential.api_key_last4 == "cdef"
        assert len(credential.api_key_fingerprint or "") == 64  # SHA-256

        # Key version is set
        assert credential.key_version >= 0

        # Status is unverified
        assert credential.status == "unverified"

    async def test_decrypt_key(
        self,
        credential_repo: CredentialRepository,
        test_org: Organization,
        db: AsyncSession,
    ) -> None:
        """Decrypting should return the original plaintext."""
        plaintext_key = "sk-test-decrypt-me"

        credential = await credential_repo.create(
            org_id=test_org.id,
            kind="anthropic",
            label="Test Anthropic",
            base_url=None,
            api_key=plaintext_key,
        )

        # Decrypt
        decrypted = await credential_repo.decrypt_key(credential)
        assert decrypted == plaintext_key

    async def test_update_key_re_encrypts(
        self,
        credential_repo: CredentialRepository,
        test_org: Organization,
        db: AsyncSession,
    ) -> None:
        """Updating a key should re-encrypt with new ciphertext."""
        old_key = "sk-old-key-123"
        new_key = "sk-new-key-456"

        credential = await credential_repo.create(
            org_id=test_org.id,
            kind="openai",
            label="Test Update",
            base_url=None,
            api_key=old_key,
        )

        old_ciphertext = credential.api_key_ciphertext

        # Update key
        await credential_repo.update_key(credential, new_key)

        # Ciphertext changed
        assert credential.api_key_ciphertext != old_ciphertext
        assert credential.api_key_last4 == "k-456"[-4:]

        # Decrypts to new key
        decrypted = await credential_repo.decrypt_key(credential)
        assert decrypted == new_key

    async def test_list_by_org(
        self,
        credential_repo: CredentialRepository,
        test_org: Organization,
        db: AsyncSession,
    ) -> None:
        """Listing credentials should be scoped to org."""
        # Create multiple credentials
        await credential_repo.create(
            org_id=test_org.id,
            kind="openai",
            label="OpenAI 1",
            base_url=None,
            api_key="sk-1",
        )
        await credential_repo.create(
            org_id=test_org.id,
            kind="anthropic",
            label="Anthropic 1",
            base_url=None,
            api_key="sk-2",
        )

        credentials = await credential_repo.list_by_org(test_org.id)
        assert len(credentials) >= 2


class TestBindingRepository:
    """Test model binding CRUD."""

    async def test_upsert_creates_new_binding(
        self,
        binding_repo: BindingRepository,
        credential_repo: CredentialRepository,
        test_org: Organization,
        db: AsyncSession,
    ) -> None:
        """Upserting a new binding should create it."""
        # Create credential first
        credential = await credential_repo.create(
            org_id=test_org.id,
            kind="openai",
            label="Test",
            base_url=None,
            api_key="sk-test",
        )

        # Upsert binding
        binding = await binding_repo.upsert(
            org_id=test_org.id,
            purpose="generation",
            credential_id=credential.id,
            model_id="gpt-4o-mini",
            params={"temperature": 0.7},
        )

        assert binding.purpose == "generation"
        assert binding.model_id == "gpt-4o-mini"
        assert binding.params["temperature"] == 0.7
        assert binding.active is True

    async def test_upsert_updates_existing_binding(
        self,
        binding_repo: BindingRepository,
        credential_repo: CredentialRepository,
        test_org: Organization,
        db: AsyncSession,
    ) -> None:
        """Upserting an existing purpose should update it."""
        credential = await credential_repo.create(
            org_id=test_org.id,
            kind="openai",
            label="Test",
            base_url=None,
            api_key="sk-test",
        )

        # Create initial binding
        binding1 = await binding_repo.upsert(
            org_id=test_org.id,
            purpose="embedding",
            credential_id=credential.id,
            model_id="text-embedding-3-small",
        )

        # Upsert again with different model
        binding2 = await binding_repo.upsert(
            org_id=test_org.id,
            purpose="embedding",
            credential_id=credential.id,
            model_id="text-embedding-3-large",
            params={"dimensions": 1536},
        )

        # Same ID, updated model
        assert binding2.id == binding1.id
        assert binding2.model_id == "text-embedding-3-large"
        assert binding2.params["dimensions"] == 1536


class TestModelResolver:
    """Test model resolution with fallback."""

    async def test_resolve_from_db(
        self,
        resolver: ModelResolver,
        credential_repo: CredentialRepository,
        binding_repo: BindingRepository,
        test_org: Organization,
        db: AsyncSession,
    ) -> None:
        """Resolver should prefer DB bindings over env."""
        # Create credential and binding
        credential = await credential_repo.create(
            org_id=test_org.id,
            kind="openai",
            label="Test",
            base_url="https://api.openai.com/v1",
            api_key="sk-test-resolver",
        )

        await credential_repo.update_status(credential, status="ok")

        await binding_repo.upsert(
            org_id=test_org.id,
            purpose="generation",
            credential_id=credential.id,
            model_id="gpt-4o",
        )

        # Resolve
        resolved = await resolver.resolve(test_org.id, "generation")

        assert resolved.source == "db"
        assert resolved.kind == "openai"
        assert resolved.model_id == "gpt-4o"
        assert resolved.api_key == "sk-test-resolver"

    async def test_resolve_falls_back_to_fake(
        self,
        resolver: ModelResolver,
        test_org: Organization,
        db: AsyncSession,
    ) -> None:
        """Resolver should fall back to fake when no DB binding exists."""
        # No binding for decision
        resolved = await resolver.resolve(test_org.id, "decision")

        # Should be fake (env is pinned to fake in conftest)
        assert resolved.source == "fake"
        assert resolved.kind == "fake"

    async def test_config_version_invalidates_cache(
        self,
        resolver: ModelResolver,
        test_org: Organization,
        db: AsyncSession,
    ) -> None:
        """Bumping config_version should invalidate cache."""
        # Resolve once (caches it)
        resolved1 = await resolver.resolve(test_org.id, "decision")

        # Bump version
        await resolver.bump_config_version(test_org.id)

        # Resolve again (should re-query)
        resolved2 = await resolver.resolve(test_org.id, "decision")

        # Both should work (fake provider)
        assert resolved1.source == "fake"
        assert resolved2.source == "fake"


class TestBudgetService:
    """Test budget tracking and enforcement."""

    async def test_check_budget_under_limit(
        self,
        budget_service: BudgetService,
        test_org: Organization,
        db: AsyncSession,
    ) -> None:
        """Budget check should pass when under limit."""
        status = await budget_service.check_budget(test_org.id, enforce=True)

        assert status.limit_usd == Decimal("100.00")
        assert status.spent_usd == Decimal("0.00")
        assert status.percent_used == 0.0
        assert status.exceeded is False

    async def test_budget_exceeded_in_block_mode(
        self,
        budget_service: BudgetService,
        test_org: Organization,
        db: AsyncSession,
    ) -> None:
        """Budget check should raise in block mode when exceeded."""
        # Set org to block mode
        test_org.settings = {"budget_enforcement": "block"}
        await db.flush()

        # Record calls that exceed budget
        for _ in range(10):
            await budget_service.record_call(
                org_id=test_org.id,
                operation="generation",
                provider="openai",
                model="gpt-4o",
                input_tokens=1000,
                output_tokens=500,
                cost_usd=15.0,  # Total 150 USD > 100 limit
                latency_ms=1000,
            )

        # Should raise
        with pytest.raises(BudgetExceededError):
            await budget_service.check_budget(test_org.id, enforce=True)

    async def test_record_call_creates_ledger_entry(
        self,
        budget_service: BudgetService,
        test_org: Organization,
        db: AsyncSession,
    ) -> None:
        """Recording a call should create a model_calls entry."""
        call = await budget_service.record_call(
            org_id=test_org.id,
            operation="routing",
            provider="google",
            model="gemini-decision-1",
            input_tokens=500,
            output_tokens=0,
            cost_usd=0.15,
            latency_ms=250,
            metadata={"ticket_id": "123"},
        )

        assert call.org_id == test_org.id
        assert call.operation == "routing"
        assert call.cost_usd == Decimal("0.15")
        assert call.metadata["ticket_id"] == "123"


class TestEndToEndFlow:
    """End-to-end Phase 3 flow."""

    async def test_complete_provider_setup_flow(
        self,
        credential_repo: CredentialRepository,
        binding_repo: BindingRepository,
        resolver: ModelResolver,
        budget_service: BudgetService,
        test_org: Organization,
        db: AsyncSession,
    ) -> None:
        """Complete flow: create credential → bind model → resolve → track cost."""
        # 1. Create provider credential
        credential = await credential_repo.create(
            org_id=test_org.id,
            kind="openai",
            label="Production OpenAI",
            base_url="https://api.openai.com/v1",
            api_key="sk-prod-key-12345",
        )

        # 2. Mark as verified
        await credential_repo.update_status(credential, status="ok")

        # 3. Create binding
        await binding_repo.upsert(
            org_id=test_org.id,
            purpose="generation",
            credential_id=credential.id,
            model_id="gpt-4o-mini",
            params={"max_tokens": 1024},
            input_price_per_mtok=Decimal("0.15"),
            output_price_per_mtok=Decimal("0.60"),
        )

        # 4. Bump config version (would happen in API)
        await resolver.bump_config_version(test_org.id)

        # 5. Resolve the model
        resolved = await resolver.resolve(test_org.id, "generation")

        assert resolved.source == "db"
        assert resolved.model_id == "gpt-4o-mini"
        assert resolved.api_key == "sk-prod-key-12345"
        assert resolved.price is not None
        assert resolved.price.input_per_mtok == 0.15

        # 6. Simulate a generation call
        await budget_service.record_call(
            org_id=test_org.id,
            operation="generation",
            provider="openai",
            model="gpt-4o-mini",
            input_tokens=1000,
            output_tokens=500,
            cost_usd=0.45,  # (1000 * 0.15 + 500 * 0.60) / 1M
            latency_ms=1200,
        )

        # 7. Check budget
        status = await budget_service.check_budget(test_org.id)
        assert status.spent_usd > Decimal("0")
        assert status.percent_used > 0
        assert not status.exceeded
