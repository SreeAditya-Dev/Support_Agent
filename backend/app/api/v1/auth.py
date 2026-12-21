"""Authentication: login, logout, `/me`, and the org bootstrap endpoint.

Session transport is an httpOnly cookie (`td_session`, SameSite=Lax) holding a
short-lived HS256 JWT. A `Bearer` token with the same value is also accepted so
scripts and the smoke test can authenticate without a cookie jar.

Login and register are rate limited per client address, and login also per e-mail
address (Redis, see ``app.core.rate_limit``).

Deliberate Week-1 omissions (see README): refresh tokens, server-side token
revocation, CSRF tokens, email verification.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.api.deps import CurrentUser, DbSession, cached_organization, get_subject
from app.api.limits import enforce, limit_by_ip
from app.core import rate_limit
from app.core.config import get_settings
from app.core.security import (
    burn_password_check,
    create_access_token,
    verify_password,
)
from app.domain.models import User
from app.domain.schemas import (
    LoginRequest,
    MeResponse,
    OrganizationRead,
    RegisterRequest,
    ScopeRead,
    UserRead,
)
from app.repositories import users as users_repo
from app.services.accounts import create_org_with_owner

router = APIRouter(tags=["auth"])

_INVALID_CREDENTIALS = "Invalid email or password"


async def _me_payload(db: DbSession, user: User, org: object) -> MeResponse:
    """Session payload: identity, org, and the resolved authorization surface.

    Capabilities and scope are recomputed from the database-backed user on every call,
    so a role or preset change applies to the next request without a re-login and the
    JWT never carries stale grants. Scope goes through ``get_subject`` (the same
    dependency the ticket/KB endpoints use) so department memberships are reflected
    here too — a role-only subject would report every scoped agent as org-wide.
    """
    subject = await get_subject(user, db)
    return MeResponse(
        user=UserRead.model_validate(user),
        org=OrganizationRead.model_validate(org),
        capabilities=sorted(subject.capabilities),
        scope=ScopeRead(
            all_departments=subject.all_departments,
            department_ids=sorted(subject.department_ids),
            lead_department_ids=sorted(subject.lead_department_ids),
            knowledge_mode=subject.knowledge_mode,
            knowledge_department_ids=sorted(subject.knowledge_department_ids),
        ),
    )


def _issue_session(response: Response, *, user: User) -> str:
    settings = get_settings()
    token = create_access_token(
        user_id=user.id,
        org_id=user.org_id,
        role=user.role,
        secret=settings.secret_key,
        ttl_minutes=settings.access_token_ttl_minutes,
    )
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=settings.access_token_ttl_minutes * 60,
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookies,
        path="/",
    )
    return token


@router.post(
    "/auth/register",
    response_model=MeResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Bootstrap an organization + its first owner",
    dependencies=[Depends(limit_by_ip(rate_limit.register_by_ip))],
)
async def register(
    payload: RegisterRequest,
    response: Response,
    db: DbSession,
) -> MeResponse:
    """Open signup for the self-hosted profile.

    Creates the organization, its owner, and the default team taxonomy, then
    logs the owner in. Not meant to stay public in a multi-tenant deployment —
    see README ("Auth flow").
    """
    org, user = await create_org_with_owner(
        db,
        org_name=payload.org_name,
        email=str(payload.email),
        password=payload.password,
        name=payload.name,
    )
    _issue_session(response, user=user)
    return await _me_payload(db, user, org)


@router.post(
    "/auth/login",
    response_model=MeResponse,
    dependencies=[Depends(limit_by_ip(rate_limit.login_by_ip))],
)
async def login(
    payload: LoginRequest,
    response: Response,
    db: DbSession,
) -> MeResponse:
    # Per account as well as per address, so a botnet cannot spread guesses across IPs.
    await enforce(
        rate_limit.login_by_email(), rate_limit.hash_identifier(str(payload.email)), response
    )
    candidates = await users_repo.find_login_candidates(db, email=str(payload.email))
    if payload.org_slug is not None:
        wanted = payload.org_slug.strip().lower()
        candidates = [(user, org) for user, org in candidates if org.slug == wanted]

    if not candidates:
        burn_password_check(payload.password)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_INVALID_CREDENTIALS)

    if len(candidates) > 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email belongs to multiple organizations; pass org_slug",
        )

    user, org = candidates[0]
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_INVALID_CREDENTIALS)
    if not user.active:
        # Verify the password first so a deactivated account cannot be used to
        # probe which emails exist; the error stays the generic one.
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_INVALID_CREDENTIALS)

    _issue_session(response, user=user)
    return await _me_payload(db, user, org)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response) -> None:
    """Clear the cookie. The JWT itself stays valid until `exp` (no denylist yet)."""
    settings = get_settings()
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookies,
    )


@router.get("/me", response_model=MeResponse)
async def me(user: CurrentUser, db: DbSession) -> MeResponse:
    org = cached_organization(db, user)
    if org is None:
        org = await users_repo.get_organization(db, org_id=user.org_id)
    if org is None:  # token for a deleted org; treat as unauthenticated
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session is stale")
    return await _me_payload(db, user, org)


@router.get("/auth/session", include_in_schema=False)
async def session_present(user: CurrentUser) -> dict[str, str]:
    """Tiny helper for the smoke script: 200 when the session cookie is valid."""
    return {"user_id": str(user.id), "role": user.role}
