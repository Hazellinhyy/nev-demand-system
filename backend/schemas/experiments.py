from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field


class AlgorithmComparisonItem(BaseModel):
    algorithm: str
    model: Optional[str] = None
    family: Optional[str] = None
    mae: Optional[float] = None
    rmse: Optional[float] = None
    mape: Optional[float] = None
    smape: Optional[float] = None
    forecast: list[int]
    forecast_values: Optional[list[int]] = None
    validation_forecast: list[int]
    validation_forecast_raw: list[float] = Field(default_factory=list)
    forecast_raw: list[float] = Field(default_factory=list)
    status: str


class CompareModelsResponse(BaseModel):
    version: str
    version_key: Optional[str] = None
    input_digest: Optional[str] = None
    base_file_digest: Optional[str] = None
    added_months: list[str] = Field(default_factory=list)
    executed_at: Optional[str] = None
    snapshot_token: Optional[str] = None
    spec_revision: Optional[str] = None
    source_digest: Optional[str] = None
    energy_type: Optional[str] = None
    vehicle: str
    maker: Optional[str] = None
    horizon: int
    months: Optional[int] = None
    train_months: Optional[int] = None
    test_months: int
    history_months: int
    history_labels: list[str]
    history_values: list[int]
    observations: list[dict[str, Any]]
    basis_rows: Optional[list[dict[str, Any]]] = None
    mode: str
    stale: bool
    extrapolation_enabled: Optional[bool] = None
    last_observation: str
    as_of: str
    date_note: str
    series_note: Optional[str] = None
    forecast_labels: list[str]
    results: list[AlgorithmComparisonItem]
    models: Optional[list[AlgorithmComparisonItem]] = None
    best_by_rmse: Optional[str] = None
    best_model: Optional[str] = None
    protocol: str


class SaveForecastRunResponse(BaseModel):
    id: int
    saved: bool


class PublishForecastRunResponse(BaseModel):
    id: int
    status: str
