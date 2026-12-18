"""Admin API surface, split by concern (plan §9).

`router` is mounted under `/api/v1/admin` by `app.api.v1.router`. Every route is
capability-gated through the aliases in `deps.py` and every mutation writes one
`audit_log` row.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.admin import access, audit, models, overview, routing, users

router = APIRouter(prefix="/admin", tags=["admin"])
router.include_router(users.router)
router.include_router(access.router)
router.include_router(routing.router)
router.include_router(models.router)
router.include_router(overview.router)
router.include_router(audit.router)
