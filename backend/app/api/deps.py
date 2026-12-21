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
from sqlalchemy import Text, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import APP_DB_ROLE, get_sessionmaker
from app.core.security import TokenError, decode_access_token
from app.domain.models import Organization, User
from app.repositories import access as access_repo
from app.services import policy
from app.services.budget import BudgetService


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
    # claim alone. Switching to the non-bypass app role, setting app.org_id, and
    # loading the access-model snapshot are bundled into the same statement:
    # Postgres evaluates the set_config calls only when the user row exists, so a
    # missing user never scopes the transaction, and from here on RLS filters
    # every tenant table to this org (the in-app org_id filters stay too). The
    # snapshot is cached on the request session so `get_subject` does not repeat
    # the four access-model reads.
    snapshot_columns = access_repo.subject_snapshot_columns(
        org_id=User.org_id,
        user_id=User.id,
        role=User.role,
        correlate=User,
    )
    row = (
        await db.execute(
            select(
                User,
                Organization,
                func.set_config("role", APP_DB_ROLE, True),
                func.set_config("app.org_id", cast(User.org_id, Text), True),
                *snapshot_columns,
            )
            .join(Organization, Organization.id == User.org_id)
            .where(User.org_id == claims.org_id, User.id == claims.user_id)
        )
    ).first()
    if row is None or not row[0].active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user, org = row[0], row[1]
    snapshot = access_repo.decode_subject_snapshot(row[4], row[5], row[6], row[7])
    db.info[_SUBJECT_SNAPSHOT_KEY] = (user.id, snapshot)
    db.info[_ORGANIZATION_KEY] = (user.org_id, org)
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def cached_organization(db: AsyncSession, user: User) -> Organization | None:
    """The caller's org already loaded alongside the user row, when available."""
    cached = db.info.get(_ORGANIZATION_KEY)
    if isinstance(cached, tuple) and len(cached) == 2 and cached[0] == user.org_id:
        return cached[1]
    return None


async def enforce_budget(user: CurrentUser, db: DbSession) -> None:
    """Refuse a model-spending request once the org's monthly budget is spent in ``block`` mode.

    Raises ``BudgetExceededError`` (mapped to HTTP 402 in ``app.main``). In ``off``/``warn``
    mode it never raises. Attach to every route that reaches a Decision, embedding or
    generation provider.
    """
    await BudgetService(db).check_budget(user.org_id, enforce=True)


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


_SUBJECT_SNAPSHOT_KEY = "subject_snapshot"
_ORGANIZATION_KEY = "organization"


def _subject_from_snapshot(
    user: User, snapshot: access_repo.SubjectSnapshot
) -> policy.Subject:
    return policy.subject_for_user(
        user.role,
        user_id=user.id,
        org_id=user.org_id,
        department_ids=snapshot.department_ids,
        lead_department_ids=snapshot.lead_department_ids,
        preset_capabilities=snapshot.preset_capabilities,
        overrides=snapshot.overrides,
        profile=snapshot.profile,
    )


async def build_subject(db: AsyncSession, user: User) -> policy.Subject:
    """Resolve one user row into a policy Subject from stored access-model rows.

    Reads the org's stored role preset, the user's permission overrides, the
    user's agent profile, and department memberships. Missing rows fall back to
    the policy defaults so an org or user created without seeding (tests, legacy
    rows) keeps the documented behaviour. Used by `get_subject` for the caller
    and by the admin preview endpoint for the target user.
    """
    snapshot = await access_repo.load_subject_snapshot(
        db, org_id=user.org_id, user_id=user.id, role=user.role
    )
    return _subject_from_snapshot(user, snapshot)


async def get_subject(user: CurrentUser, db: DbSession) -> policy.Subject:
    """Resolve the caller into a policy Subject (grants + ABAC scope).

    `get_current_user` already loaded the access-model snapshot in the same query
    as the user row and cached it on this request's session; the fallback keeps
    direct callers (tests) working.
    """
    cached = db.info.get(_SUBJECT_SNAPSHOT_KEY)
    if isinstance(cached, tuple) and len(cached) == 2 and cached[0] == user.id:
        snapshot = cached[1]
    else:
        snapshot = await access_repo.load_subject_snapshot(
            db, org_id=user.org_id, user_id=user.id, role=user.role
        )
    return _subject_from_snapshot(user, snapshot)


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
