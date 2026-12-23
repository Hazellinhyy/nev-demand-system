from __future__ import annotations

from typing import Any, Optional
from pydantic import BaseModel


class AlgorithmComparisonItem(BaseModel):
    algorithm: str
    mae: Optional[float] = None
    rmse: Optional[float] = None
    mape: Optional[float] = None
    smape: Optional[float] = None
    forecast: list[int]
    validation_forecast: list[int]
    status: str


class CompareModelsResponse(BaseModel):
    version: str
    spec_revision: Optional[str] = None
    energy_type: Optional[str] = None
    vehicle: str
    horizon: int
    test_months: int
    history_months: int
    history_labels: list[str]
    history_values: list[int]
    observations: list[dict[str, Any]]
    mode: str
    stale: bool
    last_observation: str
    as_of: str
    date_note: str
    forecast_labels: list[str]
    results: list[AlgorithmComparisonItem]
    best_by_rmse: Optional[str] = None
    protocol: str


class SaveForecastRunResponse(BaseModel):
    id: int
    saved: bool


class PublishForecastRunResponse(BaseModel):
    id: int
    status: str
