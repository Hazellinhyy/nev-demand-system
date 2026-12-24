from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from ...schemas.research import (
    Rolling,
    Battery,
    Fetch,
    Overview,
    RollingResult,
    BatteryResult,
    SyncResult,
    CollectResult,
)

from ...services.research_assets import sync_release, fetch_release
from ...services.research_service import research_overview, run_research
from ..dependencies import require_admin, require_analyst

router = APIRouter(prefix="/api/research", tags=["research"])


@router.get("/overview", response_model=Overview)
def overview(
    release_id: Optional[int] = Query(None, ge=1), user: dict = Depends(require_analyst)
) -> dict:
    return research_overview(user, release_id)


@router.post("/rolling", response_model=RollingResult)
def rolling(options: Rolling, user: dict = Depends(require_analyst)) -> dict:
    return run_research(user, "rolling", options)


@router.post("/battery", response_model=BatteryResult)
def battery(options: Battery, user: dict = Depends(require_analyst)) -> dict:
    return run_research(user, "battery", options)


@router.post("/sync", response_model=SyncResult)
def sync(user: dict = Depends(require_admin)) -> dict:
    return sync_release(user)


@router.post("/collect", response_model=CollectResult)
def collect(request: Fetch, user: dict = Depends(require_admin)) -> dict:
    return fetch_release(
        user, request.domain, request.month, request.url, request.base_id
    )
