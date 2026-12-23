from __future__ import annotations

from typing import Any, Optional
from pydantic import BaseModel


class SingleForecastMetrics(BaseModel):
    mae: float
    rmse: float
    mape: Optional[float] = None
    test_months: int
    validation_model: str


class ForecastResponse(BaseModel):
    vehicle: str
    mode: str
    stale: bool
    last_observation: str
    as_of: str
    date_note: str
    model: str
    energy_type: Optional[str] = None
    history_labels: list[str]
    history_values: list[int]
    observations: list[dict[str, Any]]
    forecast_labels: list[str]
    forecast_values: list[int]
    metrics: Optional[SingleForecastMetrics] = None
    note: str
