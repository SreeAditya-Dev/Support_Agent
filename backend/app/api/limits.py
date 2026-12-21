"""HTTP side of rate limiting: who the caller is, the 429, and the ``RateLimit-*`` headers.

Attach with ``dependencies=[Depends(limit_by_user(rate_limit.model_calls))]`` on a route.
Per-user limits resolve the session first, so an unauthenticated flood is rejected by auth
and never reaches a counter keyed on a user. The counting itself is ``app.core.rate_limit``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import Depends, HTTPException, Request, Response, status

from app.api.deps import CurrentUser, enforce_budget
from app.core import rate_limit
from app.core.config import get_settings
from app.core.rate_limit import RateLimitDecision, RateLimitRule, check_rate_limit

RuleFactory = Callable[[], RateLimitRule]


def client_ip(request: Request) -> str:
    """The caller's address. ``X-Forwarded-For`` is trusted only for the configured proxy hops.

    A client can put anything in that header, so with no proxy configured it is ignored; with
    N proxies the Nth address from the right is the one our own edge recorded.
    """
    hops = get_settings().trusted_proxy_hops
    forwarded = request.headers.get("x-forwarded-for", "")
    if hops > 0 and forwarded:
        addresses = [part.strip() for part in forwarded.split(",") if part.strip()]
        if len(addresses) >= hops:
            return addresses[-hops]
    return request.client.host if request.client else "unknown"


def _set_headers(response: Response, decision: RateLimitDecision) -> None:
    response.headers["RateLimit-Limit"] = str(decision.limit)
    response.headers["RateLimit-Remaining"] = str(decision.remaining)
    response.headers["RateLimit-Reset"] = str(decision.reset_seconds)


async def enforce(rule: RateLimitRule, identifier: str, response: Response) -> None:
    """Count one hit; raise 429 (with ``Retry-After``) once the window is spent."""
    decision = await check_rate_limit(rule, identifier)
    if not decision.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please slow down and try again shortly.",
            headers={
                "Retry-After": str(decision.reset_seconds),
                "RateLimit-Limit": str(decision.limit),
                "RateLimit-Remaining": "0",
                "RateLimit-Reset": str(decision.reset_seconds),
            },
        )
    _set_headers(response, decision)


def limit_by_ip(rule_for: RuleFactory) -> Callable[..., Awaitable[None]]:
    """Dependency factory for routes with no session (login, register)."""

    async def dependency(request: Request, response: Response) -> None:
        await enforce(rule_for(), client_ip(request), response)

    return dependency


def limit_by_user(rule_for: RuleFactory) -> Callable[..., Awaitable[None]]:
    """Dependency factory for authenticated routes that spend money or compute."""

    async def dependency(user: CurrentUser, response: Response) -> None:
        await enforce(rule_for(), str(user.id), response)

    return dependency


# Rate limit first (cheap, Redis), then the budget (one SUM over the month's model calls).
MODEL_SPEND_GUARDS = [
    Depends(limit_by_user(rate_limit.model_calls)),
    Depends(enforce_budget),
]
KB_WRITE_GUARDS = [
    Depends(limit_by_user(rate_limit.kb_write)),
    Depends(enforce_budget),
]
