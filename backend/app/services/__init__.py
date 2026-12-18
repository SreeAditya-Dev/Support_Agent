"""Business services: routing, retrieval, answering, dedupe, cost.

The routing re-exports are resolved lazily: provider adapters import
``app.services.pricing`` at module load time, and an eager import here would
make ``app.services`` -> ``routing`` -> ``providers.factory`` -> adapter ->
``app.services.pricing`` circular.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.routing import build_questions, route_ticket

__all__ = ["build_questions", "route_ticket"]


def __getattr__(name: str) -> object:
    if name == "route_ticket":
        from app.services.routing import route_ticket

        return route_ticket
    if name == "build_questions":
        from app.services.routing import build_questions

        return build_questions
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
