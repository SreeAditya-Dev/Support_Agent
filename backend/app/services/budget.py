"""Budget enforcement and tracking.

Reads month-to-date spend from `model_calls` and compares to `org.model_budget_usd`.
Three modes:
- off: no enforcement
- warn: UI badge + audit warning at 80% and 100%
- block: 402 at 100%, falls back to human queue for routing

Budget is checked before expensive operations (routing, generation).
Cached for 60 seconds to avoid query overhead.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import ModelCall, Organization

if TYPE_CHECKING:
    pass


BudgetMode = Literal["off", "warn", "block"]


@dataclass(frozen=True, slots=True)
class BudgetStatus:
    """Current budget state."""

    limit_usd: Decimal
    spent_usd: Decimal
    remaining_usd: Decimal
    percent_used: float
    mode: BudgetMode
    exceeded: bool
    warning: bool


class BudgetExceededError(Exception):
    """Raised when budget is exceeded in 'block' mode."""

    def __init__(self, status: BudgetStatus) -> None:
        self.status = status
        super().__init__(
            f"Budget exceeded: ${status.spent_usd:.2f} / ${status.limit_usd:.2f}"
        )


class BudgetService:
    """Budget enforcement and tracking."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self._cache: dict[uuid.UUID, tuple[BudgetStatus, float]] = {}
        self._ttl_seconds = 60

    async def check_budget(
        self, org_id: uuid.UUID, *, enforce: bool = True
    ) -> BudgetStatus:
        """Check current budget status.

        Args:
            org_id: Organization ID
            enforce: If True, raise BudgetExceededError when exceeded in 'block' mode

        Returns:
            Current budget status

        Raises:
            BudgetExceededError: If budget exceeded and enforce=True and mode='block'
        """
        # Check cache
        if org_id in self._cache:
            cached, timestamp = self._cache[org_id]
            if time.time() - timestamp < self._ttl_seconds:
                if enforce and cached.exceeded and cached.mode == "block":
                    raise BudgetExceededError(cached)
                return cached

        # Compute fresh
        status = await self._compute_status(org_id)

        # Cache it
        self._cache[org_id] = (status, time.time())

        # Enforce if requested
        if enforce and status.exceeded and status.mode == "block":
            raise BudgetExceededError(status)

        return status

    async def _compute_status(self, org_id: uuid.UUID) -> BudgetStatus:
        """Compute budget status from DB."""
        # Read org budget and mode
        result = await self.db.execute(
            select(
                Organization.model_budget_usd,
                Organization.settings,
            ).where(Organization.id == org_id)
        )
        row = result.one()
        limit_usd = row[0]
        settings = row[1] or {}
        mode = settings.get("budget_enforcement", "warn")

        # Sum month-to-date spend from model_calls
        now = datetime.now(UTC)
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

        result = await self.db.execute(
            select(func.sum(ModelCall.cost_usd)).where(
                ModelCall.org_id == org_id,
                ModelCall.created_at >= month_start,
            )
        )
        spent_raw = result.scalar()
        spent_usd = Decimal(str(spent_raw)) if spent_raw else Decimal("0.00")

        # Compute status
        remaining_usd = limit_usd - spent_usd
        percent_used = float(spent_usd / limit_usd * 100) if limit_usd > 0 else 0.0
        exceeded = spent_usd >= limit_usd
        warning = percent_used >= 80.0

        return BudgetStatus(
            limit_usd=limit_usd,
            spent_usd=spent_usd,
            remaining_usd=remaining_usd,
            percent_used=percent_used,
            mode=mode,  # type: ignore[arg-type]
            exceeded=exceeded,
            warning=warning,
        )

    async def record_call(
        self,
        *,
        org_id: uuid.UUID,
        operation: str,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        latency_ms: int,
        metadata: dict[str, object] | None = None,
    ) -> ModelCall:
        """Record a model call in the ledger.

        Args:
            org_id: Organization ID
            operation: Operation type (routing, generation, embedding, etc.)
            provider: Provider name (google, anthropic, etc.)
            model: Model ID
            input_tokens: Input token count
            output_tokens: Output token count
            cost_usd: Cost in USD
            latency_ms: Latency in milliseconds
            metadata: Additional metadata (fallback_from, etc.)

        Returns:
            Created model call record
        """
        call = ModelCall(
            org_id=org_id,
            operation=operation,
            provider=provider,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=Decimal(str(cost_usd)),
            latency_ms=latency_ms,
            metadata=metadata or {},
        )
        self.db.add(call)
        await self.db.flush()

        # Invalidate cache
        if org_id in self._cache:
            del self._cache[org_id]

        return call

    def clear_cache(self, org_id: uuid.UUID | None = None) -> None:
        """Clear budget cache for one org or all orgs."""
        if org_id is None:
            self._cache.clear()
        elif org_id in self._cache:
            del self._cache[org_id]
