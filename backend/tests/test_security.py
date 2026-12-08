from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.core.security import (
    TokenError,
    burn_password_check,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)

SECRET = "unit-test-secret-long-enough-for-hs256"


def test_password_hash_round_trip() -> None:
    digest = hash_password("correct horse battery staple")
    assert digest.startswith("$argon2")
    assert digest != "correct horse battery staple"
    assert verify_password("correct horse battery staple", digest)
    assert not verify_password("wrong password", digest)


def test_password_hash_is_salted() -> None:
    assert hash_password("same-password") != hash_password("same-password")


def test_verify_password_never_raises_on_a_corrupt_hash() -> None:
    assert verify_password("anything", "not-a-real-hash") is False
    assert verify_password("anything", "") is False


def test_burn_password_check_is_silent() -> None:
    burn_password_check("whatever")


def test_token_round_trip() -> None:
    user_id, org_id = uuid4(), uuid4()
    token = create_access_token(
        user_id=user_id, org_id=org_id, role="agent", secret=SECRET, ttl_minutes=30
    )
    claims = decode_access_token(token, secret=SECRET)
    assert claims.user_id == user_id
    assert claims.org_id == org_id
    assert claims.role == "agent"


def test_token_wrong_secret_is_rejected() -> None:
    token = create_access_token(
        user_id=uuid4(), org_id=uuid4(), role="owner", secret=SECRET, ttl_minutes=5
    )
    with pytest.raises(TokenError):
        decode_access_token(token, secret="a-different-secret-long-enough-32b")


def test_token_expiry_is_enforced() -> None:
    issued = datetime.now(UTC) - timedelta(minutes=10)
    token = create_access_token(
        user_id=uuid4(),
        org_id=uuid4(),
        role="owner",
        secret=SECRET,
        ttl_minutes=5,
        now=issued,
    )
    with pytest.raises(TokenError):
        decode_access_token(token, secret=SECRET)


def test_tampered_token_is_rejected() -> None:
    token = create_access_token(
        user_id=uuid4(), org_id=uuid4(), role="requester", secret=SECRET, ttl_minutes=5
    )
    head, payload, signature = token.split(".")
    with pytest.raises(TokenError):
        decode_access_token(f"{head}.{payload}x.{signature}", secret=SECRET)


def test_garbage_token_is_rejected() -> None:
    with pytest.raises(TokenError):
        decode_access_token("not.a.jwt", secret=SECRET)
