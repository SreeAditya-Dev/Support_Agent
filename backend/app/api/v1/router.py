"""v1 router aggregation."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import health, kb, tickets

router = APIRouter(prefix="/api/v1")
router.include_router(health.router)
router.include_router(tickets.router)
router.include_router(kb.router)
