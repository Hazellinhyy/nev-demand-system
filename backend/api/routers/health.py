from __future__ import annotations

from fastapi import APIRouter

from ...schemas.market import HealthResponse
from ...services.market_service import get_health

router = APIRouter(tags=["health"])


@router.get("/api/health", response_model=HealthResponse)
def health():
    return get_health()
