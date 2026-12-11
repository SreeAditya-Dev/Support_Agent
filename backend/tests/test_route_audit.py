"""Every DB-backed route must authenticate, or be explicitly allowlisted.

A route that takes ``DbSession`` without ``CurrentUser`` runs as the owner login,
which bypasses RLS on Neon (see migration 0006 and ``scope_to_org``). Such a route
is unscoped, so a new one added by mistake would silently fail open. This test
fails on any such route that is not in ``UNAUTHENTICATED_DB_ENDPOINTS``.

Routes are keyed by endpoint function, not URL path: FastAPI nests included routers
(``_IncludedRouter``) and the path prefixes are awkward to reconstruct.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from app.api.deps import get_current_user, get_db
from app.api.v1 import auth
from app.main import app

# DB-backed endpoints that run before any user/org exists: login creates the
# session and register creates the org and its owner. Nothing else may be here.
UNAUTHENTICATED_DB_ENDPOINTS: frozenset[Callable[..., object]] = frozenset(
    {auth.login, auth.register}
)


def _iter_routes(routes: list[object]) -> Iterator[APIRoute]:
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif type(route).__name__ == "_IncludedRouter":
            yield from _iter_routes(list(route.original_router.routes))  # type: ignore[attr-defined]


def _dependency_calls(dependant: Dependant) -> Iterator[object]:
    for sub in dependant.dependencies:
        yield sub.call
        yield from _dependency_calls(sub)


def test_db_routes_authenticate_or_are_allowlisted() -> None:
    db_endpoints: set[Callable[..., object]] = set()
    offenders: list[str] = []

    for route in _iter_routes(list(app.routes)):
        calls = set(_dependency_calls(route.dependant))
        if get_db not in calls:
            continue
        db_endpoints.add(route.endpoint)
        if get_current_user in calls or route.endpoint in UNAUTHENTICATED_DB_ENDPOINTS:
            continue
        offenders.append(f"{sorted(route.methods)} {route.endpoint.__name__}")

    # Guard against a vacuous pass if the walk ever stops finding routes.
    assert len(db_endpoints) >= 15, f"route walk found only {len(db_endpoints)} DB endpoints"
    assert not offenders, (
        "DB route(s) reachable without authentication (would run as owner, bypassing RLS): "
        + ", ".join(offenders)
    )
    stale = {fn.__name__ for fn in UNAUTHENTICATED_DB_ENDPOINTS} - {
        fn.__name__ for fn in db_endpoints
    }
    assert not stale, f"allowlist entries no longer match a DB route: {sorted(stale)}"
