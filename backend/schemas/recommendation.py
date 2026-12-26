"""单车滚动回测与推荐的公开响应。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .market import MarketProvenance


class ValidationPoint(BaseModel):
    fold: int
    train_start: str
    train_end: str
    month: str
    actual: int
    predicted: float
    error: float


class RollingResult(BaseModel):
    algorithm: str
    status: Literal["成功", "样本不足", "计算失败", "未收敛"]
    reason: str | None
    mae: float | None
    rmse: float | None
    mape: float | None
    smape: float | None
    points: list[ValidationPoint]


class HoldoutMetrics(BaseModel):
    mae: float
    rmse: float
    mape: float | None
    smape: float


class Holdout(BaseModel):
    peer_count: int | None = None
    weighted_note: str | None = None
    peer_note: str | None = None
    reason: str
    algorithm: str | None = None
    train_end: str | None = None
    folds: int = 0
    months: list[str] = Field(default_factory=list)
    actual: list[int] = Field(default_factory=list)
    predictions: dict[str, list[float]] = Field(default_factory=dict)
    metrics: dict[str, HoldoutMetrics] = Field(default_factory=dict)


class RollingPeriod(BaseModel):
    holdout: Holdout
    horizon: int
    folds: int
    metric: Literal["mae", "rmse"]
    volatility_pct: float | None
    seasonality: float | None
    best_algorithm: str | None
    recommended_algorithm: str | None
    recommendation_note: str
    reason: str
    results: list[RollingResult]


class ModelRecommendation(MarketProvenance):
    vehicle: str
    maker: str
    energy_type: str
    horizon: int
    version: str
    spec_revision: str
    history_months: int
    mode: str
    last_observation: str
    as_of: str
    stale: bool
    date_note: str
    volatility_pct: float | None
    seasonality: float | None
    algorithm: str | None
    reason: str
    protocol: str
    periods: list[RollingPeriod]
