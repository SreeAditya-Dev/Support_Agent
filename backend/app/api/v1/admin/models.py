"""Provider + model binding administration (plan §8, §9).

Endpoints:

* ``GET    /admin/providers``              list credentials (keys write-only)
* ``POST   /admin/providers``              create a credential
* ``PATCH  /admin/providers/{id}``         update (label, base_url, api_key)
* ``DELETE /admin/providers/{id}``         409 when bindings reference it
* ``POST   /admin/providers/{id}/verify``  test connection + discovery
* ``POST   /admin/providers/rotate-keys``  re-encrypt all credentials
* ``GET    /admin/providers/{id}/models``  discovery + catalog, filtered by purpose
* ``GET    /admin/model-catalog``          curated fallback catalog

* ``GET    /admin/model-bindings``         list bindings
* ``PUT    /admin/model-bindings/{purpose}`` upsert a binding
* ``POST   /admin/model-bindings/{purpose}/test`` purpose contract test
* ``DELETE /admin/model-bindings/{purpose}`` delete a binding
* ``GET    /admin/model-bindings/embedding/impact`` docs+tickets on old model

* ``GET    /admin/budget``                 current budget status

All routes require ``admin:models`` and write one ``audit_log`` row per mutation.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError

from app.api.deps import DbSession, subject_org_id
from app.api.v1.admin.deps import ModelsAdmin
from app.domain.schemas import (
    BindingProblem,
    BindingPurpose,
    BudgetStatusRead,
    ModelBindingRead,
    ModelBindingTestResult,
    ModelBindingUpsert,
    ModelCatalogEntry,
    ProviderCredentialCreate,
    ProviderCredentialRead,
    ProviderCredentialUpdate,
)
from app.providers.resolver import binding_problems
from app.services.provider_config import ProviderConfigService

# Module-level Query() singletons to avoid B008 (function call in default arg)
_QUERY_NONE = Query(None)

router = APIRouter(tags=["admin"])


def _service(db: DbSession) -> ProviderConfigService:
    return ProviderConfigService(db)


# --------------------------------------------------------------------------- #
# providers
# --------------------------------------------------------------------------- #

@router.get("/providers", response_model=list[ProviderCredentialRead])
async def list_providers(
    subject: ModelsAdmin,
    db: DbSession,
) -> list[ProviderCredentialRead]:
    return await _service(db).list_credentials(subject_org_id(subject))


@router.get("/model-bindings/problems", response_model=list[BindingProblem])
async def list_binding_problems(subject: ModelsAdmin, db: DbSession) -> list[BindingProblem]:
    """Bindings that cannot serve calls right now; the UI shows them to the owner on login."""
    return [
        BindingProblem(**problem)
        for problem in await binding_problems(db, subject_org_id(subject))
    ]


@router.post(
    "/providers",
    response_model=ProviderCredentialRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_provider(
    subject: ModelsAdmin,
    db: DbSession,
    payload: ProviderCredentialCreate,
) -> ProviderCredentialRead:
    try:
        return await _service(db).create_credential(
            org_id=subject_org_id(subject),
            actor_id=subject.user_id,
            kind=payload.kind,
            label=payload.label,
            base_url=payload.base_url,
            api_key=payload.api_key,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except IntegrityError as exc:
        # (org, kind, label) is unique; a bare 500 would skip CORS and look like "backend down".
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A provider with this kind and label already exists",
        ) from exc


@router.patch("/providers/{credential_id}", response_model=ProviderCredentialRead)
async def update_provider(
    subject: ModelsAdmin,
    db: DbSession,
    credential_id: UUID,
    payload: ProviderCredentialUpdate,
) -> ProviderCredentialRead:
    try:
        updated = await _service(db).update_credential(
            org_id=subject_org_id(subject),
            actor_id=subject.user_id,
            credential_id=credential_id,
            label=payload.label,
            base_url=payload.base_url,
            change_base_url=payload.change_base_url,
            api_key=payload.api_key,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Provider credential not found"
        )
    return updated


@router.delete("/providers/{credential_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_provider(
    subject: ModelsAdmin,
    db: DbSession,
    credential_id: UUID,
) -> None:
    deleted, purposes = await _service(db).delete_credential(
        org_id=subject_org_id(subject),
        actor_id=subject.user_id,
        credential_id=credential_id,
    )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Credential is referenced by bindings: {', '.join(purposes)}",
        )


@router.post("/providers/{credential_id}/verify", response_model=ProviderCredentialRead)
async def verify_provider(
    subject: ModelsAdmin,
    db: DbSession,
    credential_id: UUID,
) -> ProviderCredentialRead:
    # Need teams for decision verification; use defaults
    from app.services.routing import DEFAULT_TEAMS

    updated = await _service(db).verify_credential(
        org_id=subject_org_id(subject),
        actor_id=subject.user_id,
        credential_id=credential_id,
        teams=DEFAULT_TEAMS,
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Provider credential not found"
        )
    return updated


@router.post("/providers/rotate-keys", status_code=status.HTTP_200_OK)
async def rotate_keys(
    subject: ModelsAdmin,
    db: DbSession,
) -> dict[str, int]:
    rotated = await _service(db).rotate_keys(
        org_id=subject_org_id(subject),
        actor_id=subject.user_id,
    )
    return {"rotated": rotated}


@router.get("/providers/{credential_id}/models", response_model=list[ModelCatalogEntry])
async def provider_models(
    subject: ModelsAdmin,
    db: DbSession,
    credential_id: UUID,
    purpose: BindingPurpose | None = _QUERY_NONE,
    q: str | None = _QUERY_NONE,
) -> list[ModelCatalogEntry]:
    credential = await _service(db).cred_repo.get_by_id(credential_id, subject_org_id(subject))
    if credential is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Provider credential not found"
        )

    # Try live discovery first
    import httpx

    from app.services.provider_config import DISCOVERY_ADAPTERS

    adapter = DISCOVERY_ADAPTERS.get(credential.kind)
    discovered: list[ModelCatalogEntry] = []
    if adapter and credential.base_url:
        try:
            api_key = await _service(db).cred_repo.decrypt_key(credential)
            if api_key:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    discovered = await adapter(
                        client, credential.base_url, api_key, purpose
                    )
        except Exception as exc:  # noqa: BLE001 - fall through to catalog
            import logging

            logging.getLogger(__name__).warning(
                "live discovery failed for %s: %s", credential.kind, exc
            )

    if discovered:
        from app.services.provider_config import _catalog_filter

        return _catalog_filter(discovered, purpose, q)

    # Fallback to curated catalog
    return await _service(db).catalog(subject_org_id(subject), purpose, q)


@router.get("/model-catalog", response_model=list[ModelCatalogEntry])
async def model_catalog(
    subject: ModelsAdmin,
    db: DbSession,
    purpose: BindingPurpose | None = _QUERY_NONE,
    q: str | None = _QUERY_NONE,
) -> list[ModelCatalogEntry]:
    return await _service(db).catalog(subject_org_id(subject), purpose, q)


# --------------------------------------------------------------------------- #
# bindings
# --------------------------------------------------------------------------- #

@router.get("/model-bindings", response_model=list[ModelBindingRead])
async def list_bindings(
    subject: ModelsAdmin,
    db: DbSession,
) -> list[ModelBindingRead]:
    return await _service(db).list_bindings(subject_org_id(subject))


@router.put("/model-bindings/{purpose}", response_model=ModelBindingRead)
async def upsert_binding(
    subject: ModelsAdmin,
    db: DbSession,
    purpose: BindingPurpose,
    payload: ModelBindingUpsert,
) -> ModelBindingRead:
    if payload.purpose != purpose:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="purpose in body must match path",
        )
    return await _service(db).upsert_binding(
        org_id=subject_org_id(subject),
        actor_id=subject.user_id,
        purpose=purpose,
        credential_id=payload.credential_id,
        model_id=payload.model_id,
        params=payload.params,
        fallback_credential_id=payload.fallback_credential_id,
        fallback_model_id=payload.fallback_model_id,
        input_price_per_mtok=payload.input_price_per_mtok,
        output_price_per_mtok=payload.output_price_per_mtok,
    )


@router.post(
    "/model-bindings/{purpose}/test", response_model=ModelBindingTestResult
)
async def test_binding(
    subject: ModelsAdmin,
    db: DbSession,
    purpose: BindingPurpose,
) -> ModelBindingTestResult:
    from app.services.routing import DEFAULT_TEAMS

    return await _service(db).test_binding(
        org_id=subject_org_id(subject),
        purpose=purpose,
        teams=DEFAULT_TEAMS,
    )


@router.delete("/model-bindings/{purpose}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_binding(
    subject: ModelsAdmin,
    db: DbSession,
    purpose: BindingPurpose,
) -> None:
    ok = await _service(db).delete_binding(
        org_id=subject_org_id(subject),
        actor_id=subject.user_id,
        purpose=purpose,
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Binding not found"
        )


@router.get(
    "/model-bindings/embedding/impact", response_model=dict[str, Any]
)
async def embedding_impact(
    subject: ModelsAdmin,
    db: DbSession,
) -> dict[str, Any]:
    return await _service(db).embedding_impact(subject_org_id(subject))


# --------------------------------------------------------------------------- #
# budget
# --------------------------------------------------------------------------- #

@router.get("/budget", response_model=BudgetStatusRead)
async def budget_status(
    subject: ModelsAdmin,
    db: DbSession,
) -> BudgetStatusRead:
    raw = await _service(db).budget_status(subject_org_id(subject))
    return BudgetStatusRead(**raw)
