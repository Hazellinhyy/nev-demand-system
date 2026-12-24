from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel


class VersionsResponse(BaseModel):
    baseline: str | None
    extended: str | None
    baseline_specs: int
    approved_specs: int
    spec_revision: str


class HealthResponse(BaseModel):
    status: str
    sales_rows: int
    spec_rows: int
    months: int


class FiltersResponse(BaseModel):
    energy_types: list[str]
    makers: list[str]
    months: list[str]


class MarketProvenance(BaseModel):
    version_key: str | None = None
    source_digest: str | None = None
    base_file_digest: str | None = None
    specs_file_digest: str | None = None
    version_digest: str | None = None
    spec_digest: str | None = None
    published_snapshots: dict[str, str] | None = None


class OverviewResponse(MarketProvenance):
    total_sales: int
    vehicle_count: int
    maker_count: int
    latest_month: Optional[str] = None
    latest_sales: int
    matched_rows: int
    match_rate: float | None
    energy_matched_ratio: Optional[float] = None
    month_count: Optional[int] = None
    start_month: Optional[str] = None
    end_month: Optional[str] = None
    version: Optional[str] = None
    spec_revision: Optional[str] = None


class MonthlySeriesResponse(BaseModel):
    labels: list[str]
    values: list[int]


class TopVehicleItem(BaseModel):
    vehicle: str
    maker: str
    sales: int
    energy_type: str
    price_range: str


class TopVehiclesResponse(BaseModel):
    month: Optional[str] = None
    items: list[TopVehicleItem]


class VehicleSummaryItem(BaseModel):
    vehicle: str
    maker: str
    energy_type: str
    total_sales: int
    latest_month: str
    latest_sales: int


class VehiclesListResponse(BaseModel):
    items: list[VehicleSummaryItem]


class EnergyDistributionResponse(BaseModel):
    labels: list[str]
    sales: list[int]
    vehicles: list[int]


class DataQualityResponse(BaseModel):
    sales_rows: int
    sales_months: int
    sales_start: str | None
    sales_end: str | None
    sales_vehicles: int
    sales_makers: int
    spec_rows: int
    spec_columns_loaded: int
    energy_matched_rows: int
    multi_rank_groups: int
    energy_match_rate: float | None
    energy_types: dict[str, int]
    warnings: list[str]
    # 客观质量、版本对比与溯源指标
    month_range: Optional[List[str | None]] = None
    month_count: Optional[int] = None
    unique_vehicles: Optional[int] = None
    unique_makers: Optional[int] = None
    energy_matched_ratio: Optional[float] = None
    duplicate_keys: Optional[int] = None
    completeness_rate: Optional[float] = None
    missing_cells: Optional[int] = None
    energy_unmatched_rows: Optional[int] = None
    energy_unknown_rows: int
    pending_verify_rows: Optional[int] = None
    identity_conflict_count: Optional[int] = None
    isolated_snapshot_count: Optional[int] = None
    spec_validation_pass_rate: Optional[float] = None
    version_diff: Optional[Dict[str, Any]] = None
    provenance: Optional[Dict[str, Any]] = None
    metric_definitions: Optional[List[Dict[str, str]]] = None
