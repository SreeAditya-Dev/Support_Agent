"""Rate limiter, offline: an in-memory counter stands in for Redis."""

from __future__ import annotations

from collections import defaultdict

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api.limits import client_ip, limit_by_ip
from app.core import rate_limit
from app.core import redis as redis_store
from app.core.config import get_settings
from app.core.rate_limit import RateLimitRule, check_rate_limit, hash_identifier

RULE = RateLimitRule("test", limit=3, window_seconds=60)


class MemoryCounter:
    """Fixed-window counter with the same shape as ``redis.incr_in_window``."""

    def __init__(self) -> None:
        self.hits: dict[str, int] = defaultdict(int)

    async def __call__(self, key: str, window_seconds: int) -> tuple[int, int]:
        self.hits[key] += 1
        return self.hits[key], window_seconds


@pytest.fixture
def limiter_on(monkeypatch: pytest.MonkeyPatch) -> MemoryCounter:
    counter = MemoryCounter()
    monkeypatch.setattr(get_settings(), "rate_limit_enabled", True)
    monkeypatch.setattr(redis_store, "incr_in_window", counter)
    return counter


async def test_allows_up_to_the_limit_then_blocks(limiter_on: MemoryCounter) -> None:
    decisions = [await check_rate_limit(RULE, "alice") for _ in range(4)]

    assert [d.allowed for d in decisions] == [True, True, True, False]
    assert [d.remaining for d in decisions] == [2, 1, 0, 0]


async def test_each_identifier_has_its_own_window(limiter_on: MemoryCounter) -> None:
    for _ in range(3):
        await check_rate_limit(RULE, "alice")

    assert (await check_rate_limit(RULE, "bob")).allowed is True


async def test_disabled_limiter_never_touches_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    async def explode(key: str, window_seconds: int) -> tuple[int, int]:
        raise AssertionError("must not be called")

    monkeypatch.setattr(get_settings(), "rate_limit_enabled", False)
    monkeypatch.setattr(redis_store, "incr_in_window", explode)

    assert (await check_rate_limit(RULE, "alice")).allowed is True


async def test_redis_outage_fails_open(
    limiter_on: MemoryCounter, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def down(key: str, window_seconds: int) -> tuple[int, int]:
        raise ConnectionError("redis is down")

    monkeypatch.setattr(redis_store, "incr_in_window", down)

    assert (await check_rate_limit(RULE, "alice")).allowed is True


def test_email_keys_hold_no_plain_address_and_ignore_case() -> None:
    assert hash_identifier("Ada@Example.com ") == hash_identifier("ada@example.com")
    assert "ada" not in hash_identifier("ada@example.com")


def _app_with_limited_route() -> FastAPI:
    app = FastAPI()
    rule = RateLimitRule("route", limit=2, window_seconds=30)

    @app.post("/ping", dependencies=[Depends(limit_by_ip(lambda: rule))])
    async def ping() -> dict[str, str]:
        return {"ok": "yes"}

    return app


def test_route_returns_429_with_retry_after_once_spent(limiter_on: MemoryCounter) -> None:
    client = TestClient(_app_with_limited_route())

    first = client.post("/ping")
    assert first.status_code == 200
    assert first.headers["RateLimit-Remaining"] == "1"
    assert client.post("/ping").status_code == 200

    blocked = client.post("/ping")
    assert blocked.status_code == 429
    assert blocked.headers["Retry-After"] == "30"
    assert blocked.headers["RateLimit-Remaining"] == "0"


class _FakeRequest:
    def __init__(self, forwarded: str, peer: str) -> None:
        self.headers = {"x-forwarded-for": forwarded} if forwarded else {}
        self.client = type("Peer", (), {"host": peer})()


def test_forwarded_header_is_ignored_unless_proxies_are_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _FakeRequest("1.1.1.1, 9.9.9.9", peer="10.0.0.1")

    monkeypatch.setattr(get_settings(), "trusted_proxy_hops", 0)
    assert client_ip(request) == "10.0.0.1"  # type: ignore[arg-type]

    monkeypatch.setattr(get_settings(), "trusted_proxy_hops", 1)
    assert client_ip(request) == "9.9.9.9"  # type: ignore[arg-type]  # a client cannot spoof this


def test_login_and_register_rules_use_the_configured_numbers() -> None:
    settings = get_settings()

    assert rate_limit.login_by_ip().limit == settings.rate_limit_login_per_ip_per_minute
    assert rate_limit.login_by_email().window_seconds == 15 * 60
    assert rate_limit.register_by_ip().window_seconds == 60 * 60
