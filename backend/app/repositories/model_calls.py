"""Cost ledger — persist one row per model invocation.

Purpose strings: ``routing``, ``embedding``, ``generation``, ``groundedness``.
Callers supply raw token counts and cost; this module only writes the row.
"""

from __future__ import annotations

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
) -> ModelCall:
    """Insert one model-call ledger row and flush (does not commit).

    Parameters
    ----------
    org_id:
        The tenant that owns the call.  May be ``None`` for bootstrap calls
        that have no session yet (rare; prefer passing the org id).
    ticket_id:
        The ticket that triggered the call.  ``None`` for org-level calls
        (e.g. a re-index job).
    purpose:
        One of ``routing``, ``embedding``, ``generation``, ``groundedness``.
    provider:
        The provider name as a short string, e.g. ``anthropic``, ``gemini``,
        ``nvidia``, ``fake``.
    model:
        The model identifier used for the call.
    input_tokens / output_tokens / cached_tokens:
        Raw token counts from the provider response.
    cost_usd:
        Pre-computed cost in USD (may be 0.0 for fake providers).
    latency_ms:
        Wall-clock milliseconds, or ``None`` if not measured.
    """
    call = ModelCall(
        org_id=org_id,
        ticket_id=ticket_id,
        purpose=purpose,
        provider=provider,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_tokens=cached_tokens,
        cost_usd=Decimal(str(cost_usd)),
        latency_ms=latency_ms,
    )
    session.add(call)
    await session.flush()
    return call
