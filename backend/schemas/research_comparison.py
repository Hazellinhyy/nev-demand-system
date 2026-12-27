"""跨车型研究的输入约束及情景结果。"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .identifiers import RecordId
from .market import MarketProvenance

BookKey = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class ComparisonOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    books: list[BookKey] = Field(min_length=2, max_length=4)
    release_id: RecordId | None = None
    horizon: int = 6
    gate: float = Field(default=0.25, ge=0, le=1)
    change_pct: float = Field(default=10, ge=0, le=100)

    @field_validator("horizon")
    @classmethod
    def supported_horizon(cls, value: int) -> int:
        if value not in (1, 3, 6):
            raise ValueError("研究周期可选 1、3、6 个月")
        return value


class Capacity(BaseModel):
    month: str | None
    digest: str | None
    configs: list[dict]
    kwh_min: float | None
    kwh_median: float | None
    kwh_max: float | None


class Ablation(BaseModel):
    """同一起点、同一预测窗口逐个配对，已有误差表仍保留原始量纲。"""

    origins: int
    months: int
    count: int
    changed: int
    improved: int
    worsened: int
    naive_mae: float
    regression_mae: float
    adjusted_mae: float


class ResearchVehicle(BaseModel):
    vehicle: str
    maker: str
    book: str
    archive_id: int | None
    history: list[dict]
    forecast: list[dict]
    scores: list[dict]
    ablation: Ablation
    capacity: Capacity


class ScenarioTotal(BaseModel):
    month: str
    sales: float
    gwh: float | None


class ScenarioPoint(ScenarioTotal):
    vehicle: str
    forecast_sales: float
    kwh: float | None


class Scenario(BaseModel):
    key: Literal["conservative", "base", "optimistic"]
    name: str
    change_pct: float
    sales: float
    gwh: float | None
    monthly: list[ScenarioTotal]
    points: list[ScenarioPoint]


class ResearchComparison(MarketProvenance):
    version: str
    release_id: int | None
    supplement_hash: str
    as_of: str
    horizon: int
    gate: float
    change_pct: float
    months: list[str]
    vehicles: list[ResearchVehicle]
    scenarios: list[Scenario]
    protocol: str
    assumptions: str
