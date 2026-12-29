from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel

Dimension = Literal["vehicle", "maker", "brand"]


class Scope(BaseModel):
    """回显实际生效的筛选条件，页面据此标注统计口径。"""

    start: Optional[str] = None
    end: Optional[str] = None
    energy_type: Optional[str] = None
    maker: Optional[str] = None
    vehicle: Optional[str] = None
    vehicle_ambiguous: bool = False
    rows: int
    months: int
    start_month: Optional[str] = None
    end_month: Optional[str] = None


class MarketKpis(BaseModel):
    total_sales: int
    latest_month: Optional[str] = None
    latest_sales: int
    vehicle_count: int
    maker_count: int
    mom: Optional[float] = None
    yoy: Optional[float] = None


class MonthlyPoint(BaseModel):
    month: str
    sales: int
    mom: Optional[float] = None
    yoy: Optional[float] = None


class EnergyShare(BaseModel):
    energy_type: str
    sales: int
    vehicles: int
    share: Optional[float] = None


class SalesChange(BaseModel):
    sales: int | None
    base_sales: int | None
    delta: int | None
    growth_pct: float | None


class EnergyChange(SalesChange):
    energy_type: str
    share_pct: float | None
    base_share_pct: float | None
    share_change_pp: float | None
    contribution_pp: float | None


class GrowthBreakdown(SalesChange):
    month: str
    base_month: str
    comparison: Literal["mom", "yoy"]
    items: list[EnergyChange]


class MatchedGrowth(BaseModel):
    count: int
    changed_count: int
    breakdown: GrowthBreakdown


class MarketGrowth(GrowthBreakdown):
    matched: MatchedGrowth | None


class RankItem(BaseModel):
    rank: int | None
    name: str
    maker: Optional[str] = None
    energy_type: Optional[str] = None
    vehicle_id: Optional[str] = None
    price_range: Optional[str] = None
    ambiguous: Optional[bool] = None
    sales: int
    share: Optional[float] = None
    months: int
    vehicles: Optional[int] = None
    latest_month: Optional[str] = None
    latest_sales: int | None
    last_observation: str
    last_observed_sales: int
    mom: Optional[float] = None
    yoy: Optional[float] = None


class MarketMeta(BaseModel):
    version: str
    version_key: str
    version_digest: str
    cutoff: Optional[str] = None
    updated_at: Optional[str] = None
    available_months: list[str]
    makers: list[str]
    definitions: dict[str, str]


class DataProfile(BaseModel):
    """当前数据版本的样本概况，不受页面筛选影响，与数据质量页同口径。"""

    all_sales_rows: int
    all_sales_start: Optional[str] = None
    all_sales_end: Optional[str] = None
    spec_rows: int
    all_sales_volume: int
    all_energy_matched_rows: int
    all_energy_match_rate: Optional[float] = None
    all_energy_matched_sales: int
    all_energy_weighted_rate: Optional[float] = None
    nev_rows: int
    energy_unmatched_rows: int
    pending_verify_rows: int
    energy_unknown_rows: int


class MarketOverviewResponse(BaseModel):
    scope: Scope
    kpis: MarketKpis
    monthly: list[MonthlyPoint]
    energy: list[EnergyShare]
    growth: dict[Literal["mom", "yoy"], MarketGrowth]
    top_vehicles: list[RankItem]
    top_makers: list[RankItem]
    meta: MarketMeta
    profile: DataProfile


class RankingResponse(BaseModel):
    scope: Scope
    dim: Dimension
    q: str
    sort: str
    order: Literal["asc", "desc"]
    page: int
    page_size: int
    pages: int
    total: int
    items: list[RankItem]
    meta: MarketMeta


class VehicleMonthlyPoint(MonthlyPoint):
    energy_type: str
    price_range: str | None
    market_sales: int
    share: float | None
    rank: int


class VehicleKpis(BaseModel):
    total_sales: int
    latest_month: str
    latest_sales: int
    mom: float | None
    yoy: float | None
    market_sales: int
    market_vehicles: int
    share: float | None
    rank: int


class VehicleDetailResponse(BaseModel):
    vehicle: str
    maker: str
    brand: str
    brand_source: str
    energy_type: str
    vehicle_id: str | None
    ambiguous: bool
    price_range: str | None
    price_month: str | None
    scope: Scope
    kpis: VehicleKpis
    market_start: str
    market_end: str
    monthly: list[VehicleMonthlyPoint]
    meta: MarketMeta
