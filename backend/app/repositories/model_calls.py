"""Cost ledger — persist one row per model invocation.

Purposes recorded: ``routing``, ``embedding``, ``dedupe``, ``generation``,
``groundedness`` (``route_preview`` is stateless and is not recorded).
Callers supply raw token counts and cost; this module only writes the row.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models import ModelCall


async def record(
    session: AsyncSession,
    *,
    org_id: UUID | None,
    ticket_id: UUID | None,
    purpose: str,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int = 0,
    cost_usd: float,
    latency_ms: int | None = None,
    metadata: Mapping[str, object] | None = None,
) -> ModelCall:
    """Insert one model-call ledger row and flush (does not commit).

    ``metadata`` carries optional provenance such as ``fallback_from`` for a
    call served by a binding's fallback (plan §8.3).
    """
    call = ModelCall(
        org_id=org_id,
        ticket_id=ticket_id,
        purpose=purpose,
        provider=provider,
        model=model,
        input_tokens=max(int(input_tokens), 0),
        output_tokens=max(int(output_tokens), 0),
        cached_tokens=max(int(cached_tokens), 0),
        cost_usd=Decimal(str(cost_usd)),
        latency_ms=latency_ms,
        metadata_=dict(metadata or {}),
    )
    session.add(call)
    await session.flush()
    return call
