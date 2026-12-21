"""FastAPI dependencies: DB session, authenticated user, capability gates.

Session lifetime = request lifetime. `get_db` commits when the handler returns
and rolls back when it raises, so endpoints can stay "mutate and return" without
sprinkling commits (a 4xx rolls back any partial writes).

Authorization lives in `app.services.policy`; this module only resolves the caller's
`Subject` from the database-backed user and turns a policy answer into an HTTP status.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import get_sessionmaker, scope_to_org
from app.core.security import TokenError, decode_access_token
from app.domain.models import User
from app.repositories import access as access_repo
from app.repositories import departments as departments_repo
from app.repositories.users import get_user
from app.services import policy


async def get_db() -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise


DbSession = Annotated[AsyncSession, Depends(get_db)]


def session_token(request: Request) -> str | None:
    """Session JWT from the httpOnly cookie, or a Bearer header (scripts/CLI)."""
    settings = get_settings()
    cookie = request.cookies.get(settings.session_cookie_name)
    if cookie:
        return cookie
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        token = header[7:].strip()
        return token or None
    return None


async def get_current_user(request: Request, db: DbSession) -> User:
    token = session_token(request)
    if token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        claims = decode_access_token(token, secret=get_settings().secret_key)
    except TokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    # Re-read the user so a deleted account or a changed role takes effect
    # immediately, and so `org_id` always comes from the database, never a token
    # claim alone.
    user = await get_user(db, org_id=claims.org_id, user_id=claims.user_id)
    if user is None or not user.active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
            headers={"WWW-Authenticate": "Bearer"},
        )
    # From here on the request runs as the non-bypass app role, so RLS filters
    # every tenant table to this user's org (the in-app org_id filters stay too).
    await scope_to_org(db, user.org_id)
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_role(*roles: str) -> Callable[..., Awaitable[User]]:
    """Dependency factory: `Depends(require_role(UserRole.owner))`."""
    allowed = frozenset(roles)

    async def dependency(user: CurrentUser) -> User:
        if user.role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires role: {', '.join(sorted(allowed))}",
            )
        return user

    return dependency


async def build_subject(db: AsyncSession, user: User) -> policy.Subject:
    """Resolve one user row into a policy Subject from stored access-model rows.

    Reads the org's stored role preset, the user's permission overrides, the
    user's agent profile, and department memberships. Missing rows fall back to
    the policy defaults so an org or user created without seeding (tests, legacy
    rows) keeps the documented behaviour. Used by `get_subject` for the caller
    and by the admin preview endpoint for the target user.
    """
    preset = await access_repo.get_role_preset(
        db, org_id=user.org_id, role=user.role
    )
    overrides = await access_repo.list_overrides(
        db, org_id=user.org_id, user_id=user.id
    )
    profile = await access_repo.get_agent_profile(
        db, org_id=user.org_id, user_id=user.id
    )
    memberships = await departments_repo.memberships_for_user(
        db, org_id=user.org_id, user_id=user.id
    )
    profile_scope: policy.ProfileScope | None = None
    if profile is not None:
        profile_scope = policy.ProfileScope(
            all_departments=profile.all_departments,
            knowledge_mode=(
                "all" if profile.knowledge_mode == "all" else "departments"
            ),
            knowledge_department_ids=frozenset(profile.knowledge_department_ids or ()),
        )
    return policy.subject_for_user(
        user.role,
        user_id=user.id,
        org_id=user.org_id,
        department_ids=frozenset(m.department_id for m in memberships),
        lead_department_ids=frozenset(
            m.department_id for m in memberships if m.is_lead
        ),
        preset_capabilities=list(preset.capabilities) if preset is not None else None,
        overrides={row.capability: row.effect for row in overrides},
        profile=profile_scope,
    )


async def get_subject(user: CurrentUser, db: DbSession) -> policy.Subject:
    """Resolve the caller into a policy Subject (grants + ABAC scope).

    FastAPI caches the `DbSession` dependency, so these reads share the request's
    session and connection with `get_current_user`.
    """
    return await build_subject(db, user)


SubjectDep = Annotated[policy.Subject, Depends(get_subject)]


async def get_ticket_scope(subject: SubjectDep) -> policy.TicketScope:
    return policy.ticket_scope(subject)


TicketScopeDep = Annotated[policy.TicketScope, Depends(get_ticket_scope)]


async def get_retrieval_scope(subject: SubjectDep) -> policy.RetrievalScope:
    return policy.retrieval_scope(subject)


RetrievalScopeDep = Annotated[policy.RetrievalScope, Depends(get_retrieval_scope)]


def subject_org_id(subject: policy.Subject) -> UUID:
    """The caller's org; every request-time Subject carries one.

    Role-level Subjects (presets, unit tests) have none, so a handler that needs the
    org fails loudly instead of writing rows scoped to `None`.
    """
    if subject.org_id is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Session is missing its organisation",
        )
    return subject.org_id


def require_capability(*capabilities: str) -> Callable[..., Awaitable[policy.Subject]]:
    """Dependency factory: `Depends(require_capability("admin:models"))`.

    Every named capability must be held; the 403 names the missing ones. Capability
    keys are not secrets, so echoing them keeps the failure diagnosable.
    """
    required = frozenset(capabilities)

    async def dependency(subject: SubjectDep) -> policy.Subject:
        missing = sorted(c for c in required if not policy.allowed(subject, c))
        if missing:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires capability: {', '.join(missing)}",
            )
        return subject

    # Read by tests/test_route_audit.py to prove every /admin/* route is gated.
    dependency.required_capabilities = required  # type: ignore[attr-defined]
    return dependency
