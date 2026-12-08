from __future__ import annotations

from app.core.db import is_pooled_endpoint, normalize_url


def test_libpq_url_is_rewritten_for_asyncpg() -> None:
    url = normalize_url("postgresql://user:pw@host:5432/db?sslmode=require")
    assert url.drivername == "postgresql+asyncpg"
    # asyncpg rejects `sslmode`; it must arrive as `ssl`
    assert "sslmode" not in url.query
    assert url.query["ssl"] == "require"


def test_channel_binding_is_stripped() -> None:
    url = normalize_url(
        "postgresql://u:p@ep-x-pooler.aws.neon.tech/neondb"
        "?sslmode=require&channel_binding=require"
    )
    assert "channel_binding" not in url.query
    assert url.query["ssl"] == "require"


def test_already_async_url_is_left_alone() -> None:
    url = normalize_url("postgresql+asyncpg://u:p@localhost/triagedesk")
    assert url.drivername == "postgresql+asyncpg"
    assert dict(url.query) == {}


def test_explicit_ssl_wins_over_sslmode() -> None:
    url = normalize_url("postgresql://u:p@h/db?sslmode=verify-full&ssl=require")
    assert url.query["ssl"] == "require"
    assert "sslmode" not in url.query


def test_pooler_detection() -> None:
    assert is_pooled_endpoint(
        normalize_url("postgresql://u:p@ep-x-pooler.c-9.us-east-2.aws.neon.tech/db")
    )
    assert is_pooled_endpoint(normalize_url("postgresql://u:p@pgbouncer.internal/db"))
    assert not is_pooled_endpoint(normalize_url("postgresql://u:p@db.example.com/db"))
    assert not is_pooled_endpoint(normalize_url("postgresql://u:p@localhost/db"))
