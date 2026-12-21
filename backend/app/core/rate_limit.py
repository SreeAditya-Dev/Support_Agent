"""Fixed-window rate limiting on Redis counters (framework-free).

The HTTP side (headers, 429, who the caller is) lives in ``app.api.limits``; this module
only answers "may this key do one more thing in this window?".

Failure policy: when Redis cannot be reached the limiter **fails open** and logs. Locking
every user out because a cache is down is the worse failure, and the daily agent cap, the
budget gate and the groundedness gate still bound spend and harm.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.core import redis as redis_store
from app.core.config import get_settings

logger = logging.getLogger(__name__)

# (key, window_seconds) -> (hits_in_window, seconds_until_reset)
WindowCounter = Callable[[str, int], Awaitable[tuple[int, int]]]


@dataclass(frozen=True, slots=True)
class RateLimitRule:
    """``limit`` hits per ``window_seconds`` for one named bucket."""

    name: str
    limit: int
    window_seconds: int


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int


def _unlimited(rule: RateLimitRule) -> RateLimitDecision:
    return RateLimitDecision(True, rule.limit, rule.limit, rule.window_seconds)


def hash_identifier(value: str) -> str:
    """Stable, non-reversible key part so e-mail addresses never sit in Redis keys."""
    return hashlib.sha256(value.strip().lower().encode()).hexdigest()[:32]


async def check_rate_limit(
    rule: RateLimitRule,
    identifier: str,
    *,
    counter: WindowCounter | None = None,
) -> RateLimitDecision:
    """Count one hit for ``identifier`` against ``rule`` and say whether it is allowed."""
    if not get_settings().rate_limit_enabled or rule.limit <= 0:
        return _unlimited(rule)
    count_hit = counter or redis_store.incr_in_window
    key = redis_store.cache_key("rl", rule.name, identifier)
    try:
        count, reset_seconds = await count_hit(key, rule.window_seconds)
    except Exception:  # noqa: BLE001 - any Redis/network failure must not take the API down
        logger.warning("rate limiter unavailable; allowing %s request", rule.name, exc_info=True)
        return _unlimited(rule)
    return RateLimitDecision(
        allowed=count <= rule.limit,
        limit=rule.limit,
        remaining=max(rule.limit - count, 0),
        reset_seconds=reset_seconds,
    )


# --------------------------------------------------------------------------- #
# the rules (numbers come from settings so ops can tune them without a deploy)
# --------------------------------------------------------------------------- #
_MINUTE, _QUARTER_HOUR, _HOUR = 60, 15 * 60, 60 * 60


def login_by_ip() -> RateLimitRule:
    return RateLimitRule("login-ip", get_settings().rate_limit_login_per_ip_per_minute, _MINUTE)


def login_by_email() -> RateLimitRule:
    limit = get_settings().rate_limit_login_per_email_per_15_minutes
    return RateLimitRule("login-email", limit, _QUARTER_HOUR)


def register_by_ip() -> RateLimitRule:
    return RateLimitRule("register", get_settings().rate_limit_register_per_ip_per_hour, _HOUR)


def ticket_create() -> RateLimitRule:
    limit = get_settings().rate_limit_ticket_create_per_user_per_minute
    return RateLimitRule("ticket-create", limit, _MINUTE)


def model_calls() -> RateLimitRule:
    return RateLimitRule(
        "model-calls", get_settings().rate_limit_model_calls_per_user_per_minute, _MINUTE
    )


def kb_write() -> RateLimitRule:
    limit = get_settings().rate_limit_kb_write_per_user_per_minute
    return RateLimitRule("kb-write", limit, _MINUTE)
