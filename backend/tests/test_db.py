from __future__ import annotations

from app.core.db import direct_url, is_pooled_endpoint, normalize_url
from app.repositories.users import normalize_email, normalize_slug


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


def test_direct_url_strips_the_pooler_suffix() -> None:
    url = direct_url(
        "postgresql://u:p@ep-x-pooler.c-9.us-east-2.aws.neon.tech/neondb?sslmode=require"
    )
    assert url.host == "ep-x.c-9.us-east-2.aws.neon.tech"
    assert not is_pooled_endpoint(url)
    assert url.query["ssl"] == "require"


def test_direct_url_is_idempotent_for_unpooled_hosts() -> None:
    url = direct_url("postgresql://u:p@db.internal:5432/triagedesk")
    assert url.host == "db.internal"
    assert url.drivername == "postgresql+asyncpg"


def test_email_normalisation() -> None:
    assert normalize_email("  Ada@Example.COM ") == "ada@example.com"


def test_slug_normalisation() -> None:
    assert normalize_slug("Acme Support, Inc.") == "acme-support-inc"
    assert normalize_slug("  ") == "org"
    assert normalize_slug("Ünïcode Ltd") == "unicode-ltd"
