"""Password hashing and session tokens.

Passwords: `pwdlib` with Argon2id (the library's recommended configuration).
Tokens: a short-lived HS256 JWT stored in an httpOnly cookie. There is no
refresh token and no server-side revocation list yet (Week 7 hardening) — a
logout only clears the cookie, so a stolen token stays valid until `exp`.

This module is deliberately framework-free so it can be unit-tested without a
database or an HTTP client.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from pwdlib import PasswordHash

ALGORITHM = "HS256"

_password_hash = PasswordHash.recommended()

# A real Argon2id hash of an unguessable throwaway string. Verifying against it
# when the email is unknown keeps the login endpoint's timing roughly constant
# instead of leaking account existence through a fast 401.
_DUMMY_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=4$wFk03GzfPcyYC9A22dA88A$"
    "K9x4FpfLFDCpmAfuSDbkYJUH2fRiVO2k0q18mDc8ibg"
)


class TokenError(Exception):
    """Token missing, malformed, expired, or signed with the wrong key."""


@dataclass(frozen=True, slots=True)
class TokenClaims:
    user_id: UUID
    org_id: UUID
    role: str


def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Never raises: a corrupt/legacy hash is a failed login, not a 500."""
    try:
        return _password_hash.verify(password, password_hash)
    except Exception:  # noqa: BLE001 - hashing backends raise several types
        return False


def burn_password_check(password: str) -> None:
    """Equalise login timing when the email does not exist."""
    verify_password(password, _DUMMY_HASH)


def create_access_token(
    *,
    user_id: UUID,
    org_id: UUID,
    role: str,
    secret: str,
    ttl_minutes: int,
    now: datetime | None = None,
) -> str:
    issued_at = now or datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "org": str(org_id),
        "role": role,
        "iat": int(issued_at.timestamp()),
        "exp": int((issued_at + timedelta(minutes=ttl_minutes)).timestamp()),
    }
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


def decode_access_token(
    token: str,
    *,
    secret: str,
    now: datetime | None = None,
) -> TokenClaims:
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            options={"require": ["exp", "sub", "org"]},
            # PyJWT compares against wall-clock time; `now` only exists so tests
            # can simulate an expired token without sleeping.
            leeway=0,
        )
    except jwt.PyJWTError as exc:  # covers ExpiredSignatureError, InvalidSignatureError…
        raise TokenError(str(exc)) from exc

    if now is not None and int(payload["exp"]) < int(now.timestamp()):
        raise TokenError("token expired")

    try:
        return TokenClaims(
            user_id=UUID(str(payload["sub"])),
            org_id=UUID(str(payload["org"])),
            role=str(payload["role"]),
        )
    except (KeyError, ValueError) as exc:
        raise TokenError("malformed token claims") from exc
