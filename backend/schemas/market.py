from __future__ import annotations

from typing import Optional
from pydantic import BaseModel


class VersionsResponse(BaseModel):
    baseline: str
    extended: str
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


class OverviewResponse(BaseModel):
    total_sales: int
    vehicle_count: int
    maker_count: int
    latest_month: Optional[str] = None
    latest_sales: int
    matched_rows: int
    match_rate: float
    start_month: Optional[str] = None
    end_month: Optional[str] = None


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
    sales_start: str
    sales_end: str
    sales_vehicles: int
    sales_makers: int
    spec_rows: int
    spec_columns_loaded: int
    energy_matched_rows: int
    multi_rank_groups: int
    energy_match_rate: float
    energy_types: dict[str, int]
    warnings: list[str]
