from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from ...schemas.forecast import ForecastResponse
from ...services.forecast_service import get_forecast
from ..dependencies import require_analyst

router = APIRouter(tags=["forecast"])


@router.get("/api/forecast", response_model=ForecastResponse)
def forecast(
    vehicle: str,
    horizon: int = Query(6, ge=1, le=12),
    energy_type: Optional[str] = None,
    user=Depends(require_analyst),
):
    return get_forecast(vehicle=vehicle, horizon=horizon, energy_type=energy_type)
