"""v1 router aggregation."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import (
    admin,
    analytics,
    auth,
    departments,
    health,
    kb,
    suggestions,
    teams,
    tickets,
)

router = APIRouter(prefix="/api/v1")
router.include_router(health.router)
router.include_router(auth.router)
router.include_router(teams.router)
router.include_router(departments.router)
router.include_router(tickets.router)
router.include_router(suggestions.router)
router.include_router(kb.router)
router.include_router(admin.router)
router.include_router(departments.admin_router)
router.include_router(analytics.router)
