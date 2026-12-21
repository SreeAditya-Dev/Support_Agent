"""Every DB-backed route must authenticate, or be explicitly allowlisted.

A route that takes ``DbSession`` without ``CurrentUser`` runs as the owner login,
which bypasses RLS on Neon (see migration 0006 and ``scope_to_org``). Such a route
is unscoped, so a new one added by mistake would silently fail open. This test
fails on any such route that is not in ``UNAUTHENTICATED_DB_ENDPOINTS``.

Routes are keyed by endpoint function, not URL path: FastAPI nests included routers
(``_IncludedRouter``) and the path prefixes are awkward to reconstruct.
"""

from __future__ import annotations

import ast
import inspect
import textwrap
from collections.abc import Callable, Iterator
from pathlib import Path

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


# --------------------------------------------------------------------------- #
# admin surface (plan §11, Phase 5)
# --------------------------------------------------------------------------- #

#: Mutating admin routes that change no stored configuration, so they write no
#: audit row. ``test_binding`` and ``verify`` only call the provider.
AUDIT_EXEMPT_ENDPOINTS: frozenset[str] = frozenset({"test_binding"})

_ADMIN_MODULE_PREFIX = "app.api.v1.admin"
_AUDIT_SOURCE_ROOTS = ("app/services", "app/repositories", "app/api/v1")


def _is_admin_route(route: APIRoute) -> bool:
    return route.endpoint.__module__.startswith(_ADMIN_MODULE_PREFIX) or route.path.startswith(
        "/admin"
    )


def _admin_routes() -> list[APIRoute]:
    return [route for route in _iter_routes(list(app.routes)) if _is_admin_route(route)]


def _audit_writers() -> set[str]:
    """Names of functions whose body calls ``audit_repo.record(...)``."""
    writers: set[str] = set()
    root = Path(__file__).resolve().parents[1]
    for source_root in _AUDIT_SOURCE_ROOTS:
        for path in sorted((root / source_root).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                if any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "record"
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == "audit_repo"
                    for call in ast.walk(node)
                ):
                    writers.add(node.name)
    return writers


def _called_names(func: Callable[..., object]) -> set[str]:
    tree = ast.parse(textwrap.dedent(inspect.getsource(func)))
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Attribute):
            names.add(node.func.attr)
        elif isinstance(node.func, ast.Name):
            names.add(node.func.id)
    return names


def test_admin_routes_are_capability_gated() -> None:
    """Every `/admin/*` route carries a `require_capability` dependency.

    That dependency resolves the `Subject` through `get_current_user`, so a gated
    route is also an authenticated one: 401 unauthenticated, 403 without the
    capability. A new admin route added without a gate fails here.
    """
    routes = _admin_routes()
    assert len(routes) >= 30, f"route walk found only {len(routes)} admin routes"

    ungated: list[str] = []
    for route in routes:
        granted = {
            cap
            for call in _dependency_calls(route.dependant)
            for cap in getattr(call, "required_capabilities", ())
        }
        if not granted:
            ungated.append(f"{sorted(route.methods)} {route.path}")
        assert get_current_user in set(_dependency_calls(route.dependant)), (
            f"admin route resolves no user: {sorted(route.methods)} {route.path}"
        )

    assert not ungated, "admin route(s) without require_capability: " + ", ".join(ungated)


def test_admin_mutations_write_an_audit_row() -> None:
    """Every admin mutation reaches `audit_repo.record`, directly or via a service."""
    writers = _audit_writers()
    assert "update_role_preset" in writers, "audit-writer scan found nothing; fix the walk"

    silent: list[str] = []
    for route in _admin_routes():
        if route.methods <= {"GET", "HEAD", "OPTIONS"}:
            continue
        if route.endpoint.__name__ in AUDIT_EXEMPT_ENDPOINTS:
            continue
        if not (_called_names(route.endpoint) & (writers | {"record"})):
            silent.append(f"{sorted(route.methods)} {route.path}")

    assert not silent, "admin mutation(s) that write no audit row: " + ", ".join(silent)


def test_audit_exemptions_still_exist() -> None:
    names = {route.endpoint.__name__ for route in _admin_routes()}
    assert AUDIT_EXEMPT_ENDPOINTS <= names, (
        f"stale audit exemption(s): {sorted(AUDIT_EXEMPT_ENDPOINTS - names)}"
    )
