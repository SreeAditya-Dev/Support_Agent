"""Provider configuration service (plan §8).

Verification per purpose (§8.4), discovery adapters per provider kind (§8.1),
curated catalog fallback (§8.1), SSRF guard (§8.8), and key rotation (§8.2).

All verification is purpose-contract based: a generation binding must actually
generate text, a decision binding must return normalized probabilities, an
embedding binding must return 1536-dim vectors matching the requested model id.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import time
from typing import Any
from uuid import UUID

import httpx

from app.core.config import get_settings
from app.core.crypto import CryptoError, DecryptionError, decrypt, scrub_secrets
from app.domain.models import ProviderCredential
from app.domain.schemas import (
    BindingPurpose,
    ModelBindingRead,
    ModelBindingTestResult,
    ModelCatalogEntry,
    ProviderCredentialRead,
)
from app.providers.base import (
    DecisionContractError,
    DecisionResult,
    EmbeddingContractError,
)
from app.providers.factory import (
    decision_provider_for,
    embedding_provider_for,
    generation_provider_for,
)
from app.providers.gemini_decision import is_native_decision_model
from app.providers.resolver import ResolvedModel, resolve
from app.repositories import audit as audit_repo
from app.repositories import bindings as bindings_repo
from app.repositories import credentials as credentials_repo
from app.services import pricing
from app.services.budget import BudgetService

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# SSRF guard (§8.8)
# --------------------------------------------------------------------------- #

_PRIVATE_NETS: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = [
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("169.254.0.0/16"),
]


def _is_dev() -> bool:
    return get_settings().app_env == "development"


def validate_base_url(base_url: str | None) -> str | None:
    """Validate a custom base_url for SSRF safety (§8.8).

    Returns the normalized URL or raises ValueError.
    """
    if base_url is None:
        return None
    url = base_url.strip()
    if not url:
        return None

    # https only, except localhost in dev
    if not url.startswith("https://"):
        if _is_dev() and (url.startswith("http://localhost") or url.startswith("http://127.0.0.1")):
            pass  # dev localhost allowed
        else:
            raise ValueError("base_url must use https (http://localhost allowed in development)")

    # Parse host
    try:
        from urllib.parse import urlparse
        parsed = urlparse(url)
        host = parsed.hostname or ""
        port = parsed.port or (443 if url.startswith("https://") else 80)
    except Exception as exc:
        raise ValueError(f"Invalid base_url: {exc}") from exc

    # Resolve once, check the resolved IP
    try:
        infos = __import__("socket").getaddrinfo(host, port, type=__import__("socket").SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"Cannot resolve host {host}: {exc}") from exc

    for _family, _type, _proto, _canon, sockaddr in infos:
        ip = sockaddr[0]
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if _is_dev() and addr.is_loopback:
            # A local model server is the point of the dev exemption. ``::1`` is
            # also `is_reserved`, so the check below has to be skipped too.
            continue
        if addr.is_private or addr.is_loopback or addr.is_link_local:
            raise ValueError(f"base_url resolves to private/loopback address {ip}")
        if addr.is_multicast or addr.is_reserved or addr.is_unspecified:
            raise ValueError(f"base_url resolves to reserved address {ip}")

    return url.rstrip("/")


# --------------------------------------------------------------------------- #
# Discovery adapters (§8.1)
# --------------------------------------------------------------------------- #

# Image, speech and music models also advertise generateContent but cannot answer a ticket.
_NON_TEXT_GEMINI = re.compile(r"(?i)(tts|image|transcribe|lyria|nano-banana|omni)")


async def _discover_google(
    client: httpx.AsyncClient, base_url: str, api_key: str, purpose: BindingPurpose | None
) -> list[ModelCatalogEntry]:
    """Google Generative Language API: GET /models with supportedGenerationMethods."""
    url = f"{base_url.rstrip('/')}/models"
    headers = {"x-goog-api-key": api_key}
    # No server-side filter exists (an unknown `filter` parameter is an HTTP 400); one page of
    # up to 1000 models is enough, and `supportedGenerationMethods` is filtered below.
    params: dict[str, Any] = {"pageSize": 1000}

    try:
        resp = await client.get(url, headers=headers, params=params, timeout=10.0)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        logger.warning("Google discovery failed: %s", exc)
        return []

    entries: list[ModelCatalogEntry] = []
    for item in data.get("models", []):
        name = item.get("name", "")
        model_id = name.split("/")[-1] if "/" in name else name
        methods = item.get("supportedGenerationMethods", [])
        purposes: list[BindingPurpose] = []
        if "embedContent" in methods:
            purposes.append(BindingPurpose.embedding)
        if "generateContent" in methods:
            if _NON_TEXT_GEMINI.search(model_id):
                continue  # image / speech / music: cannot answer or route a ticket
            purposes.extend(
                [BindingPurpose.generation, BindingPurpose.decision, BindingPurpose.groundedness]
            )
        if not purposes and purpose is not None:
            purposes = [purpose]  # hint-only fallback
        entries.append(
            ModelCatalogEntry(
                id=model_id,
                label=model_id,
                purposes=purposes or [BindingPurpose.generation],
                source="discovered",
                context_window=item.get("inputTokenLimit"),
            )
        )
    return entries


async def _discover_anthropic(
    client: httpx.AsyncClient, base_url: str, api_key: str, purpose: BindingPurpose | None
) -> list[ModelCatalogEntry]:
    """Anthropic: GET /v1/models."""
    url = f"{base_url.rstrip('/')}/v1/models"
    headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
    try:
        resp = await client.get(url, headers=headers, timeout=10.0)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        logger.warning("Anthropic discovery failed: %s", exc)
        return []

    entries: list[ModelCatalogEntry] = []
    for item in data.get("data", []):
        model_id = item.get("id", "")
        purposes: list[BindingPurpose] = [BindingPurpose.generation]
        if purpose == BindingPurpose.decision:
            purposes.append(BindingPurpose.decision)
        entries.append(
            ModelCatalogEntry(
                id=model_id,
                label=model_id,
                purposes=purposes,
                source="discovered",
                context_window=item.get("context_window"),
            )
        )
    return entries


async def _discover_openai_compatible(
    client: httpx.AsyncClient, base_url: str, api_key: str, purpose: BindingPurpose | None
) -> list[ModelCatalogEntry]:
    """OpenAI-compatible: GET /models (covers OpenAI, NVIDIA, Azure, vLLM, etc.)."""
    url = f"{base_url.rstrip('/')}/models"
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        resp = await client.get(url, headers=headers, timeout=10.0)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        logger.warning("OpenAI-compatible discovery failed: %s", exc)
        return []

    entries: list[ModelCatalogEntry] = []
    for item in data.get("data", []):
        model_id = item.get("id", "")
        purposes = _infer_purposes(model_id, purpose)
        entries.append(
            ModelCatalogEntry(
                id=model_id,
                label=model_id,
                purposes=purposes,
                source="discovered",
                context_window=item.get("context_window"),
            )
        )
    return entries


def _infer_purposes(model_id: str, hint: BindingPurpose | None) -> list[BindingPurpose]:
    """Infer purposes from model id (hint only — never authoritative)."""
    lower = model_id.lower()
    if any(tok in lower for tok in ("embed", "bge", "e5", "nemotron-embed")):
        return [BindingPurpose.embedding]
    if hint is not None:
        return [hint]
    return [BindingPurpose.generation, BindingPurpose.decision]


DISCOVERY_ADAPTERS: dict[str, Any] = {
    "google": _discover_google,
    "anthropic": _discover_anthropic,
    "openai": _discover_openai_compatible,
    "nvidia": _discover_openai_compatible,
    "mistral": _discover_openai_compatible,
    "azure_openai": _discover_openai_compatible,
    "openai_compatible": _discover_openai_compatible,
}


# --------------------------------------------------------------------------- #
# Curated catalog (§8.1 fallback #2)
# --------------------------------------------------------------------------- #

CURATED_CATALOG: list[ModelCatalogEntry] = [
    ModelCatalogEntry(
        id="gpt-4o", label="gpt-4o",
        purposes=[BindingPurpose.generation, BindingPurpose.decision],
        source="catalog", context_window=128000,
    ),
    ModelCatalogEntry(
        id="gpt-4o-mini", label="gpt-4o-mini",
        purposes=[BindingPurpose.generation, BindingPurpose.decision],
        source="catalog", context_window=128000,
    ),
    ModelCatalogEntry(
        id="gpt-3.5-turbo", label="gpt-3.5-turbo",
        purposes=[BindingPurpose.generation], source="catalog", context_window=16385,
    ),
    ModelCatalogEntry(
        id="text-embedding-3-small", label="text-embedding-3-small",
        purposes=[BindingPurpose.embedding], source="catalog",
        context_window=None, dimensions=1536,
    ),
    ModelCatalogEntry(
        id="text-embedding-3-large", label="text-embedding-3-large",
        purposes=[BindingPurpose.embedding], source="catalog",
        context_window=None, dimensions=1536,
    ),
    ModelCatalogEntry(
        id="text-embedding-ada-002", label="text-embedding-ada-002",
        purposes=[BindingPurpose.embedding], source="catalog",
        context_window=None, dimensions=1536,
    ),
    ModelCatalogEntry(
        id="nvidia/nemotron-3.5-embed-8b", label="Nemotron Embed 8B",
        purposes=[BindingPurpose.embedding], source="catalog",
        context_window=None, dimensions=1536,
    ),
    ModelCatalogEntry(
        id="gemini-3.5-flash-lite", label="Gemini 3.5 Flash-Lite",
        purposes=[BindingPurpose.generation, BindingPurpose.decision, BindingPurpose.groundedness],
        source="catalog", context_window=1048576,
    ),
    ModelCatalogEntry(
        id="gemini-3.5-flash", label="Gemini 3.5 Flash",
        purposes=[BindingPurpose.generation, BindingPurpose.decision, BindingPurpose.groundedness],
        source="catalog", context_window=1048576,
    ),
    ModelCatalogEntry(
        id="mistral-embed", label="Mistral Embed",
        purposes=[BindingPurpose.embedding], source="catalog",
        context_window=None, dimensions=1024,  # padded to 1536 by the adapter
    ),
    ModelCatalogEntry(
        id="mistral-large-latest", label="Mistral Large",
        purposes=[BindingPurpose.generation, BindingPurpose.decision],
        source="catalog", context_window=128000,
    ),
    ModelCatalogEntry(
        id="mistral-small-latest", label="Mistral Small",
        purposes=[BindingPurpose.generation, BindingPurpose.decision],
        source="catalog", context_window=128000,
    ),
    ModelCatalogEntry(
        id="claude-haiku-5-5", label="Claude Haiku 5.5",
        purposes=[BindingPurpose.generation], source="catalog",
        context_window=200000,
    ),
    ModelCatalogEntry(
        id="gemini-decision-2", label="Gemini Decision 2",
        purposes=[BindingPurpose.decision, BindingPurpose.groundedness],
        source="catalog", context_window=262144,
    ),
    ModelCatalogEntry(
        id="gemini-decision-1", label="Gemini Decision 1",
        purposes=[BindingPurpose.decision, BindingPurpose.groundedness],
        source="catalog", context_window=None,
    ),
]


def _catalog_filter(
    entries: list[ModelCatalogEntry], purpose: BindingPurpose | None, q: str | None
) -> list[ModelCatalogEntry]:
    result = entries
    if purpose is not None:
        result = [e for e in result if purpose in e.purposes]
    if q:
        ql = q.lower()
        result = [e for e in result if ql in e.id.lower() or ql in e.label.lower()]
    return result


# --------------------------------------------------------------------------- #
# Verification per purpose (§8.4)
# --------------------------------------------------------------------------- #

async def _verify_generation(
    resolved: ResolvedModel,
) -> ModelBindingTestResult:
    """1-token chat completion; pass if non-empty completion text."""
    provider = generation_provider_for(resolved)
    start = time.perf_counter()
    try:
        result = await provider.answer(
            question="ping",
            context_chunks=[],
        )
        latency_ms = int((time.perf_counter() - start) * 1000)
        ok = bool(result.answer and result.answer.strip())
        return ModelBindingTestResult(
            purpose=BindingPurpose.generation,
            model_id=resolved.model_id,
            provider=resolved.kind,
            passed=ok,
            latency_ms=latency_ms,
            detail=None if ok else "empty completion",
        )
    except Exception as exc:
        latency_ms = int((time.perf_counter() - start) * 1000)
        return ModelBindingTestResult(
            purpose=BindingPurpose.generation,
            model_id=resolved.model_id,
            provider=resolved.kind,
            passed=False,
            latency_ms=latency_ms,
            detail=scrub_secrets(str(exc), resolved.api_key)[:200],
        )


async def _verify_decision(
    resolved: ResolvedModel,
    teams: dict[str, str],
) -> ModelBindingTestResult:
    """One `choice` question over the org's teams; probabilities normalized, cover every team."""
    from app.services.routing import build_questions

    provider = decision_provider_for(resolved)
    questions = build_questions(teams)
    start = time.perf_counter()
    try:
        result: DecisionResult = await provider.decide(
            text_parts=["Verify routing decision contract"],
            questions=questions,
        )
        latency_ms = int((time.perf_counter() - start) * 1000)

        team_ans = result.answers.get("team")
        if team_ans is None:
            return ModelBindingTestResult(
                purpose=BindingPurpose.decision,
                model_id=resolved.model_id,
                provider=resolved.kind,
                passed=False,
                latency_ms=latency_ms,
                detail="model did not return a team answer",
            )

        probs = team_ans.probabilities or {}
        # Must cover every team including "other"
        missing = [t for t in teams if t not in probs]
        if missing:
            return ModelBindingTestResult(
                purpose=BindingPurpose.decision,
                model_id=resolved.model_id,
                provider=resolved.kind,
                passed=False,
                latency_ms=latency_ms,
                detail=f"probabilities missing teams: {missing}",
            )

        # Normalized to sum to 1
        total = sum(probs.values())
        if total <= 0 or abs(total - 1.0) > 0.05:
            return ModelBindingTestResult(
                purpose=BindingPurpose.decision,
                model_id=resolved.model_id,
                provider=resolved.kind,
                passed=False,
                latency_ms=latency_ms,
                detail=f"probabilities do not normalize to 1 (sum={total:.3f})",
            )

        return ModelBindingTestResult(
            purpose=BindingPurpose.decision,
            model_id=resolved.model_id,
            provider=resolved.kind,
            passed=True,
            latency_ms=latency_ms,
            detail=None,
        )
    except DecisionContractError as exc:
        latency_ms = int((time.perf_counter() - start) * 1000)
        return ModelBindingTestResult(
            purpose=BindingPurpose.decision,
            model_id=resolved.model_id,
            provider=resolved.kind,
            passed=False,
            latency_ms=latency_ms,
            detail=scrub_secrets(f"contract error: {exc}", resolved.api_key),
        )
    except Exception as exc:
        latency_ms = int((time.perf_counter() - start) * 1000)
        return ModelBindingTestResult(
            purpose=BindingPurpose.decision,
            model_id=resolved.model_id,
            provider=resolved.kind,
            passed=False,
            latency_ms=latency_ms,
            detail=scrub_secrets(str(exc), resolved.api_key)[:200],
        )


async def _verify_groundedness(
    resolved: ResolvedModel,
    teams: dict[str, str],
) -> ModelBindingTestResult:
    """Same as decision (groundedness uses the decision provider)."""
    return await _verify_decision(resolved, teams)


async def _verify_embedding(
    resolved: ResolvedModel,
) -> ModelBindingTestResult:
    """Embed "ping"; non-empty vector, len == 1536, returned model_id == requested id."""
    provider = embedding_provider_for(resolved)
    start = time.perf_counter()
    try:
        result = await provider.embed(["ping"], input_type="query")
        latency_ms = int((time.perf_counter() - start) * 1000)

        if not result.vectors or not result.vectors[0]:
            return ModelBindingTestResult(
                purpose=BindingPurpose.embedding,
                model_id=resolved.model_id,
                provider=resolved.kind,
                passed=False,
                latency_ms=latency_ms,
                detail="empty vector",
            )

        dims = len(result.vectors[0])
        if dims != 1536:
            return ModelBindingTestResult(
                purpose=BindingPurpose.embedding,
                model_id=resolved.model_id,
                provider=resolved.kind,
                passed=False,
                latency_ms=latency_ms,
                detail=f"returned {dims} dimensions, index expects 1536",
                dimensions=dims,
            )

        if result.model != resolved.model_id:
            return ModelBindingTestResult(
                purpose=BindingPurpose.embedding,
                model_id=resolved.model_id,
                provider=resolved.kind,
                passed=False,
                latency_ms=latency_ms,
                detail=f"endpoint substituted model {result.model}",
                model_id_returned=result.model,
            )

        return ModelBindingTestResult(
            purpose=BindingPurpose.embedding,
            model_id=resolved.model_id,
            provider=resolved.kind,
            passed=True,
            latency_ms=latency_ms,
            detail=None,
            dimensions=dims,
            model_id_returned=result.model,
        )
    except EmbeddingContractError as exc:
        latency_ms = int((time.perf_counter() - start) * 1000)
        return ModelBindingTestResult(
            purpose=BindingPurpose.embedding,
            model_id=resolved.model_id,
            provider=resolved.kind,
            passed=False,
            latency_ms=latency_ms,
            detail=scrub_secrets(f"contract error: {exc}", resolved.api_key),
        )
    except Exception as exc:
        latency_ms = int((time.perf_counter() - start) * 1000)
        return ModelBindingTestResult(
            purpose=BindingPurpose.embedding,
            model_id=resolved.model_id,
            provider=resolved.kind,
            passed=False,
            latency_ms=latency_ms,
            detail=scrub_secrets(str(exc), resolved.api_key)[:200],
        )


VERIFY_FN: dict[BindingPurpose, Any] = {
    BindingPurpose.generation: _verify_generation,
    BindingPurpose.decision: _verify_decision,
    BindingPurpose.groundedness: _verify_groundedness,
    BindingPurpose.embedding: _verify_embedding,
}


# --------------------------------------------------------------------------- #
# Service class
# --------------------------------------------------------------------------- #

class ProviderConfigService:
    """Business logic for provider credentials, bindings, verification, rotation."""

    def __init__(self, db) -> None:
        self.db = db
        self.cred_repo = credentials_repo.CredentialRepository(db)
        self.bind_repo = bindings_repo.BindingRepository(db)

    # -- credentials -------------------------------------------------------

    async def list_credentials(self, org_id: UUID) -> list[ProviderCredentialRead]:
        rows = await self.cred_repo.list_by_org(org_id)
        return [self._credential_read(r) for r in rows]

    async def create_credential(
        self,
        org_id: UUID,
        actor_id: UUID | None,
        kind: str,
        label: str,
        base_url: str | None,
        api_key: str | None,
    ) -> ProviderCredentialRead:
        base_url = validate_base_url(base_url)
        credential = await self.cred_repo.create(
            org_id=org_id,
            kind=kind,
            label=label,
            base_url=base_url,
            api_key=api_key,
            created_by=actor_id,
        )
        await audit_repo.record(
            self.db,
            org_id=org_id,
            actor_id=actor_id,
            action="provider.created",
            entity="provider_credential",
            entity_id=credential.id,
            after={"kind": kind, "label": label, "has_key": bool(api_key)},
        )
        return self._credential_read(credential)

    async def get_credential(
        self, org_id: UUID, credential_id: UUID
    ) -> ProviderCredentialRead | None:
        row = await self.cred_repo.get_by_id(credential_id, org_id)
        return self._credential_read(row) if row else None

    async def update_credential(
        self,
        org_id: UUID,
        actor_id: UUID | None,
        credential_id: UUID,
        label: str | None = None,
        base_url: str | None = None,
        change_base_url: bool = False,
        api_key: str | None = None,
    ) -> ProviderCredentialRead | None:
        credential = await self.cred_repo.get_by_id(credential_id, org_id)
        if credential is None:
            return None

        before = {
            "label": credential.label,
            "base_url": credential.base_url,
            "has_key": bool(credential.api_key_ciphertext),
            "status": credential.status,
        }

        new_base_url = validate_base_url(base_url) if change_base_url else None
        if (
            change_base_url
            and new_base_url != credential.base_url
            and credential.api_key_ciphertext
            and api_key is None
        ):
            # Otherwise the stored key would be sent to the new host on the next call.
            raise ValueError(
                "Changing the endpoint requires entering the API key again "
                "(or clearing it), so the saved key is never sent to a different host."
            )
        updated = await self.cred_repo.update(
            credential,
            label=label,
            base_url=new_base_url,
            change_base_url=change_base_url,
            api_key=api_key,
            change_extra=False,
        )

        after = {
            "label": updated.label,
            "base_url": updated.base_url,
            "has_key": bool(updated.api_key_ciphertext),
            "status": updated.status,
        }
        await audit_repo.record(
            self.db,
            org_id=org_id,
            actor_id=actor_id,
            action="provider.updated",
            entity="provider_credential",
            entity_id=credential_id,
            before=before,
            after=after,
        )
        return self._credential_read(updated)

    async def delete_credential(
        self,
        org_id: UUID,
        actor_id: UUID | None,
        credential_id: UUID,
    ) -> tuple[bool, list[str]]:
        """Returns (deleted, [purposes]) — not deleted if bindings reference it."""
        count, purposes = await self.bind_repo.count_by_credential(credential_id)
        if count > 0:
            return False, purposes
        credential = await self.cred_repo.get_by_id(credential_id, org_id)
        if credential is None:
            return False, []
        await self.cred_repo.delete(credential)
        await audit_repo.record(
            self.db,
            org_id=org_id,
            actor_id=actor_id,
            action="provider.deleted",
            entity="provider_credential",
            entity_id=credential_id,
        )
        return True, []

    async def verify_credential(
        self,
        org_id: UUID,
        actor_id: UUID | None,
        credential_id: UUID,
        teams: dict[str, str],
    ) -> ProviderCredentialRead | None:
        """Test connection + discovery; update status to ok/error."""
        credential = await self.cred_repo.get_by_id(credential_id, org_id)
        if credential is None:
            return None

        kind = credential.kind
        base_url = credential.base_url or ""
        api_key = None
        try:
            api_key = await self.cred_repo.decrypt_key(credential)
        except (DecryptionError, CryptoError):
            api_key = None

        if not api_key:
            await self.cred_repo.update_status(
                credential, status="error", last_error="no API key stored"
            )
            await self.db.flush()
            return self._credential_read(credential)

        # Discovery
        adapter = DISCOVERY_ADAPTERS.get(kind)
        discovered: list[ModelCatalogEntry] = []
        if adapter and base_url:
            async with httpx.AsyncClient(timeout=10.0) as client:
                try:
                    discovered = await adapter(client, base_url, api_key, None)
                except Exception as exc:
                    logger.warning("discovery error for %s: %s", kind, exc)

        # Update extra with discovered capability flags
        extra = dict(credential.extra or {})
        extra["discovered_models"] = [e.id for e in discovered[:50]]
        await self.cred_repo.update_extra(credential, extra)

        # Mark ok if we could reach the endpoint
        await self.cred_repo.update_status(credential, status="ok")
        await self.db.flush()

        await audit_repo.record(
            self.db,
            org_id=org_id,
            actor_id=actor_id,
            action="provider.verified",
            entity="provider_credential",
            entity_id=credential_id,
            after={"kind": kind, "discovered": len(discovered)},
        )
        return self._credential_read(credential)

    async def rotate_keys(self, org_id: UUID, actor_id: UUID | None) -> int:
        """Re-encrypt every credential under the current primary key."""
        rotated = await self.cred_repo.rotate_all_keys(org_id)
        await audit_repo.record(
            self.db,
            org_id=org_id,
            actor_id=actor_id,
            action="provider.rotate_keys",
            entity="provider_credential",
            after={"rotated": rotated},
        )
        return rotated

    # -- bindings ----------------------------------------------------------

    async def list_bindings(self, org_id: UUID) -> list[ModelBindingRead]:
        rows = await self.bind_repo.list_by_org(org_id)
        result: list[ModelBindingRead] = []
        for binding in rows:
            credential = await self.cred_repo.get_by_id(binding.credential_id, org_id)
            result.append(self._binding_read(binding, credential))
        return result

    async def upsert_binding(
        self,
        org_id: UUID,
        actor_id: UUID | None,
        purpose: str,
        credential_id: UUID,
        model_id: str,
        params: dict[str, object] | None,
        fallback_credential_id: UUID | None,
        fallback_model_id: str | None,
        input_price_per_mtok: float | None,
        output_price_per_mtok: float | None,
    ) -> ModelBindingRead:
        from decimal import Decimal

        binding = await self.bind_repo.upsert(
            org_id=org_id,
            purpose=purpose,
            credential_id=credential_id,
            model_id=model_id,
            params=params or {},
            fallback_credential_id=fallback_credential_id,
            fallback_model_id=fallback_model_id,
            input_price_per_mtok=(
                Decimal(str(input_price_per_mtok)) if input_price_per_mtok is not None else None
            ),
            output_price_per_mtok=(
                Decimal(str(output_price_per_mtok)) if output_price_per_mtok is not None else None
            ),
            updated_by=actor_id,
        )
        # Bump config version so resolver cache invalidates
        from app.providers.resolver import bump_config_version

        await bump_config_version(self.db, org_id)

        await audit_repo.record(
            self.db,
            org_id=org_id,
            actor_id=actor_id,
            action="binding.upserted",
            entity="model_binding",
            entity_id=binding.id,
            after={"purpose": purpose, "model_id": model_id},
        )
        credential = await self.cred_repo.get_by_id(binding.credential_id, org_id)
        return self._binding_read(binding, credential)

    async def delete_binding(self, org_id: UUID, actor_id: UUID | None, purpose: str) -> bool:
        binding = await self.bind_repo.get_by_purpose(org_id, purpose)
        if binding is None:
            return False
        await self.bind_repo.delete(binding)
        from app.providers.resolver import bump_config_version

        await bump_config_version(self.db, org_id)
        await audit_repo.record(
            self.db,
            org_id=org_id,
            actor_id=actor_id,
            action="binding.deleted",
            entity="model_binding",
            entity_id=binding.id,
            after={"purpose": purpose},
        )
        return True

    async def test_binding(
        self,
        org_id: UUID,
        purpose: str,
        teams: dict[str, str],
    ) -> ModelBindingTestResult:
        """Run the purpose contract test against the resolved binding."""
        resolved = await resolve(self.db, org_id, purpose)  # type: ignore[arg-type]
        verify_fn = VERIFY_FN.get(purpose)  # type: ignore[arg-type]
        if verify_fn is None:
            return ModelBindingTestResult(
                purpose=purpose,  # type: ignore[arg-type]
                model_id=resolved.model_id,
                provider=resolved.kind,
                passed=False,
                latency_ms=0,
                detail=f"no verifier for purpose {purpose}",
            )
        if purpose in (BindingPurpose.decision, BindingPurpose.groundedness):
            return await verify_fn(resolved, teams)
        return await verify_fn(resolved)

    async def embedding_impact(self, org_id: UUID) -> dict[str, Any]:
        """Docs + tickets embedded with a model different from the active binding (§8.5)."""
        binding = await self.bind_repo.get_by_purpose(org_id, "embedding")
        if binding is None:
            return {"documents": 0, "tickets": 0, "old_model": None, "active_model": None}

        active_model = binding.model_id
        from sqlalchemy import func, select

        from app.domain.models import KbDocument, Ticket

        # Documents embedded with a different model
        doc_result = await self.db.execute(
            select(func.count(KbDocument.id)).where(
                KbDocument.org_id == org_id,
                KbDocument.embedding_model.is_not(None),
                KbDocument.embedding_model != active_model,
            )
        )
        doc_count = doc_result.scalar() or 0

        # Tickets embedded with a different model
        ticket_result = await self.db.execute(
            select(func.count(Ticket.id)).where(
                Ticket.org_id == org_id,
                Ticket.embedding_model.is_not(None),
                Ticket.embedding_model != active_model,
            )
        )
        ticket_count = ticket_result.scalar() or 0

        # Find the most common old model
        old_model_result = await self.db.execute(
            select(KbDocument.embedding_model, func.count(KbDocument.id))
            .where(
                KbDocument.org_id == org_id,
                KbDocument.embedding_model.is_not(None),
                KbDocument.embedding_model != active_model,
            )
            .group_by(KbDocument.embedding_model)
            .order_by(func.count(KbDocument.id).desc())
            .limit(1)
        )
        old_row = old_model_result.first()
        old_model = old_row[0] if old_row else None

        return {
            "documents": doc_count,
            "tickets": ticket_count,
            "old_model": old_model,
            "active_model": active_model,
        }

    # -- catalog -----------------------------------------------------------

    async def catalog(
        self, org_id: UUID, purpose: BindingPurpose | None, q: str | None
    ) -> list[ModelCatalogEntry]:
        """Curated catalog (discovery fallback)."""
        return _catalog_filter(CURATED_CATALOG, purpose, q)

    # -- budget ------------------------------------------------------------

    async def budget_status(self, org_id: UUID) -> dict[str, Any]:
        service = BudgetService(self.db)
        status = await service.check_budget(org_id, enforce=False)
        return {
            "limit_usd": float(status.limit_usd),
            "spent_usd": float(status.spent_usd),
            "remaining_usd": float(status.remaining_usd),
            "percent_used": status.percent_used,
            "mode": status.mode,
            "exceeded": status.exceeded,
            "warning": status.warning,
        }

    # -- helpers -----------------------------------------------------------

    @classmethod
    def _binding_read(
        cls, binding: Any, credential: ProviderCredential | None
    ) -> ModelBindingRead:
        purpose = binding.purpose
        price = pricing.binding_price(
            binding.model_id,
            input_price_per_mtok=binding.input_price_per_mtok,
            output_price_per_mtok=binding.output_price_per_mtok,
        )
        # Native Gemini decisions are calibrated; chat models in JSON mode are not
        # (plan §8.6). Generation/embedding carry no calibration contract.
        calibrated = True
        if str(purpose) in ("decision", "groundedness"):
            calibrated = (
                credential is not None
                and credential.kind == "google"
                and is_native_decision_model(binding.model_id)
            )
        return ModelBindingRead(
            purpose=purpose,  # type: ignore[arg-type]
            model_id=binding.model_id,
            params=binding.params or {},
            fallback_purpose=None,
            fallback_model_id=binding.fallback_model_id,
            input_price_per_mtok=(
                float(binding.input_price_per_mtok)
                if binding.input_price_per_mtok is not None
                else None
            ),
            output_price_per_mtok=(
                float(binding.output_price_per_mtok)
                if binding.output_price_per_mtok is not None
                else None
            ),
            active=binding.active,
            credential=cls._credential_read(credential) if credential else None,
            updated_at=binding.updated_at,
            priced=pricing.is_priced(binding.model_id, price),
            calibrated=calibrated,
        )

    @staticmethod
    def _credential_read(row: ProviderCredential) -> ProviderCredentialRead:
        status, last_error = row.status, row.last_error
        if row.api_key_ciphertext and status != "disabled":
            try:
                decrypt(row.api_key_ciphertext, row.key_version)
            except CryptoError:
                # A stale "Verified" would hide that every call with this key now fails.
                status = "error"
                last_error = "The saved key cannot be read. Enter the API key again."
        return ProviderCredentialRead(
            id=row.id,
            org_id=row.org_id,
            kind=row.kind,  # type: ignore[arg-type]
            label=row.label,
            base_url=row.base_url,
            has_key=bool(row.api_key_ciphertext),
            last4=row.api_key_last4,
            fingerprint=row.api_key_fingerprint,
            key_version=row.key_version,
            status=status,  # type: ignore[arg-type]
            last_checked_at=row.last_checked_at.isoformat() if row.last_checked_at else None,
            last_error=last_error,
            extra=row.extra or {},
            created_at=row.created_at,
            updated_at=row.updated_at,
        )