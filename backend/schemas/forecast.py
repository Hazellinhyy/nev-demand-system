from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from .freshness import ChargingMonth
from .market import MarketProvenance


class SingleReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    vehicle: str = Field(min_length=1, max_length=120)
    energy_type: str | None = Field(None, max_length=50)
    algorithm: str | None = Field("auto", max_length=40)
    horizon: Literal[1, 3, 6, 12]
    expected_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class SingleForecastMetrics(BaseModel):
    mae: float
    rmse: float
    mape: Optional[float] = None
    smape: Optional[float] = None
    test_months: int
    train_months: Optional[int] = None
    validation_model: str


class ForecastHistoryResponse(BaseModel):
    """只读取销量序列，不拟合模型。"""

    vehicle: str
    maker: Optional[str] = None
    energy_type: Optional[str] = None
    history_months: int
    version_digest: str
    history_labels: list[str]
    history_values: list[int]
    observations: list[dict[str, Any]]
    mode: str
    stale: bool
    last_observation: str
    as_of: str
    date_note: str
    version: Optional[str] = None
    version_key: Optional[str] = None


class PeerCalibration(BaseModel):
    origin: str
    peers: int
    factors: list[float]
    sample_digest: str


class PeerInputs(BaseModel):
    fit: PeerCalibration
    validation: PeerCalibration | None
    parameters: dict[str, Any]


class ForecastResponse(MarketProvenance):
    peer_inputs: PeerInputs | None = None
    vehicle: str
    maker: Optional[str] = None
    algorithm: Optional[str] = None
    months: Optional[int] = None
    mode: str
    stale: bool
    last_observation: str
    as_of: str
    date_note: str
    model: str
    selected_model: Optional[str] = None
    energy_type: Optional[str] = None
    version: Optional[str] = None
    spec_revision: Optional[str] = None
    history_labels: list[str]
    history_values: list[int]
    observations: list[dict[str, Any]]
    basis_rows: Optional[list[dict[str, Any]]] = None
    forecast_labels: list[str]
    forecast_values: list[int]
    metrics: Optional[SingleForecastMetrics] = None
    note: str
    series_note: Optional[str] = None


class ContextHistory(BaseModel):
    months: list[str]
    sales: list[int]
    other_sales: list[int]
    competitors: list[int]
    prices: list[float | None]


class ContextMethod(BaseModel):
    key: str
    name: str
    mae: float
    rmse: float
    wape: float | None
    smape: float | None
    forecast: list[int]


class ContextWindow(BaseModel):
    train_end: str
    months: list[str]
    actual: list[int]
    predictions: dict[str, list[float]]
    price_used: bool


class FactorMetrics(BaseModel):
    mae: float
    rmse: float
    wape: float | None


class PairedScore(BaseModel):
    baseline: FactorMetrics
    augmented: FactorMetrics
    average: FactorMetrics
    wins: int
    mae_saved: float
    wape_saved: float | None


class FactorPath(BaseModel):
    origin: str
    months: list[str]
    prediction: list[float]
    reason: str
    features: list[dict[str, float]]


class FactorWindow(FactorPath):
    actual: list[int]
    baseline: list[float]
    average: list[float]


class FactorTest(BaseModel):
    key: Literal["policy", "charging", "price", "attention", "combined"]
    windows: list[FactorWindow]
    current: FactorPath
    folds: int
    points: int
    score: PairedScore | None
    common_score: PairedScore | None


class FactorSignal(BaseModel):
    month: str
    available: str
    value: float
    url: str


class CohortRow(BaseModel):
    key: Literal["policy", "charging", "price", "attention", "combined"]
    wape: float = Field(ge=0, allow_inf_nan=False)
    wins: int = Field(ge=0)


class FactorCohort(BaseModel):
    vehicles: int = Field(gt=0)
    points: int = Field(gt=0)
    origins: list[str]
    baseline: float = Field(ge=0, allow_inf_nan=False)
    average: float = Field(ge=0, allow_inf_nan=False)
    rows: list[CohortRow]


class FactorStudy(BaseModel):
    protocol: str
    reason: str
    digest: str
    definitions: dict[str, str]
    issues: dict[str, str]
    events: list[dict[str, Any]]
    series: dict[str, list[FactorSignal]]
    at_origin: dict[str, dict[str, FactorSignal | None]]
    results: list[FactorTest]
    cohort: FactorCohort | None


class ContextResponse(BaseModel):
    """同窗比较所用的真实输入、逐折预测及使用完整历史生成的外推。"""

    vehicle: str
    maker: str | None
    energy_type: str
    history_months: int
    as_of: str
    version_key: str
    version_digest: str
    target: str
    limitation: str
    inputs: ContextHistory
    charging_at_origin: dict[str, ChargingMonth | None]
    factors: FactorStudy
    price_break: str
    forecast_labels: list[str]
    horizon: int
    available: bool
    reason: str | None
    min_months: int
    folds: int
    points: int
    methods: list[ContextMethod]
    windows: list[ContextWindow]
    price_used: bool
    price_count: int
    price_folds: int
    price_reason: str | None = None
    protocol: str
