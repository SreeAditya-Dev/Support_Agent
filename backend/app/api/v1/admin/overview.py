"""Admin overview + usage read models (plan §10.2, §8.7).

`GET /admin/overview` composes one screen's worth of data in a single request:
org identity, budget, the four binding rows, entity counts and the last five
audit events. `GET /admin/usage` is month-to-date spend grouped by purpose and
model with unpriced models labelled explicitly rather than silently summing to
zero.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbSession, subject_org_id
from app.api.v1.admin.audit import actor_names, serialize_entry
from app.api.v1.admin.deps import ModelsAdmin, OrgAdmin
from app.domain.models import (
    Department,
    KbDocument,
    ModelCall,
    Organization,
    Team,
    User,
)
from app.domain.schemas import (
    OrganizationRead,
    OverviewBudget,
    OverviewCounts,
    OverviewRead,
    UsageLine,
    UsageRead,
)
from app.repositories import audit as audit_repo
from app.services import pricing
from app.services.provider_config import ProviderConfigService

router = APIRouter(tags=["admin"])


def _month_start() -> datetime:
    now = datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def _count(db: AsyncSession, statement: Select[tuple[int]]) -> int:
    result = await db.execute(statement)
    return int(result.scalar() or 0)


def _binding_priced(
    model_id: str, input_price: float | None, output_price: float | None
) -> bool:
    price = pricing.binding_price(
        model_id,
        input_price_per_mtok=input_price,
        output_price_per_mtok=output_price,
    )
    return pricing.is_priced(model_id, price)


@router.get("/overview", response_model=OverviewRead)
async def overview(subject: OrgAdmin, db: DbSession) -> OverviewRead:
    org_id = subject_org_id(subject)
    org = await db.get(Organization, org_id)
    if org is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organisation not found")

    service = ProviderConfigService(db)
    bindings = await service.list_bindings(org_id)
    budget = OverviewBudget(**await service.budget_status(org_id))
    budget.unpriced_bindings = sum(
        1
        for binding in bindings
        if not _binding_priced(
            binding.model_id, binding.input_price_per_mtok, binding.output_price_per_mtok
        )
    )

    counts = OverviewCounts(
        people=await _count(
            db,
            select(func.count(User.id)).where(User.org_id == org_id, User.active.is_(True)),
        ),
        departments=await _count(
            db,
            select(func.count(Department.id)).where(
                Department.org_id == org_id, Department.active.is_(True)
            ),
        ),
        teams=await _count(
            db,
            select(func.count(Team.id)).where(Team.org_id == org_id, Team.active.is_(True)),
        ),
        documents=await _count(
            db,
            select(func.count(KbDocument.id)).where(
                KbDocument.org_id == org_id, KbDocument.status == "ready"
            ),
        ),
    )

    recent = await audit_repo.list_entries(db, org_id=org_id, limit=5)
    names = await actor_names(db, org_id, recent)

    return OverviewRead(
        org=OrganizationRead.model_validate(org),
        budget=budget,
        bindings=bindings,
        counts=counts,
        recent_audit=[serialize_entry(entry, names.get(entry.actor_id)) for entry in recent],
    )


@router.get("/usage", response_model=UsageRead)
async def usage(subject: ModelsAdmin, db: DbSession) -> UsageRead:
    """Month-to-date ledger totals by purpose + model, unpriced rows flagged."""
    org_id = subject_org_id(subject)
    since = _month_start()

    service = ProviderConfigService(db)
    bindings = await service.list_bindings(org_id)
    overridden: set[tuple[str, str]] = {
        (binding.purpose.value, binding.model_id)
        for binding in bindings
        if binding.input_price_per_mtok is not None
        or binding.output_price_per_mtok is not None
    }

    statement = (
        select(
            ModelCall.purpose,
            ModelCall.model,
            func.count(ModelCall.id),
            func.coalesce(func.sum(ModelCall.input_tokens), 0),
            func.coalesce(func.sum(ModelCall.output_tokens), 0),
            func.coalesce(func.sum(ModelCall.cost_usd), 0),
        )
        .where(ModelCall.org_id == org_id, ModelCall.created_at >= since)
        .group_by(ModelCall.purpose, ModelCall.model)
        .order_by(func.sum(ModelCall.cost_usd).desc(), ModelCall.purpose, ModelCall.model)
    )
    rows = (await db.execute(statement)).all()

    lines: list[UsageLine] = []
    for purpose, model, calls, input_tokens, output_tokens, cost in rows:
        priced = (purpose, model) in overridden or model in pricing.PRICES
        lines.append(
            UsageLine(
                purpose=purpose,
                model=model,
                calls=int(calls),
                input_tokens=int(input_tokens),
                output_tokens=int(output_tokens),
                cost_usd=float(cost),
                priced=priced,
            )
        )

    return UsageRead(
        since=since,
        total_usd=sum(line.cost_usd for line in lines),
        unpriced_calls=sum(line.calls for line in lines if not line.priced),
        lines=lines,
    )
