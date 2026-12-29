from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel


class VersionsResponse(BaseModel):
    showcase: bool
    baseline_digest: str
    extended_digest: str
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
    version_key: Literal["baseline", "extended"]
    version_digest: str
    energy_types: list[str]
    makers: list[str]
    months: list[str]


class MarketDigests(BaseModel):
    source_digest: str | None = None
    base_file_digest: str | None = None
    specs_file_digest: str | None = None
    version_digest: str | None = None
    spec_digest: str | None = None
    published_snapshots: dict[str, str] | None = None


class MarketProvenance(MarketDigests):
    version_key: str | None = None


class OverviewResponse(MarketProvenance):
    scope_rows: int
    all_sales_rows: int
    all_energy_matched_rows: int
    all_energy_match_rate: float | None
    all_sales_start: str | None
    all_sales_end: str | None
    spec_rows: int
    all_sales_volume: int
    all_energy_matched_sales: int
    all_energy_weighted_rate: float | None
    nev_rows: int
    energy_unmatched_rows: int
    pending_verify_rows: int
    energy_unknown_rows: int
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
    ambiguous: bool
    vehicle_id: str | None
    vehicle: str
    maker: str
    sales: int
    energy_type: str
    price_range: str


class TopVehiclesResponse(BaseModel):
    month: Optional[str] = None
    items: list[TopVehicleItem]


class VehicleSummaryItem(BaseModel):
    ambiguous: bool
    vehicle_id: str | None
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


ReasonCode = Literal["early", "no_evidence", "multiple", "unknown", "unspecified"]
IssueKind = Literal[
    "unclassified",
    "unmatched",
    "pending",
    "unknown",
    "missing",
    "multi_rank",
    "ambiguous",
    "gap",
    "volatility",
]
CoreField = Literal["month", "rank", "vehicle", "sales", "maker", "price_range"]


class ReasonCount(BaseModel):
    code: ReasonCode
    label: str
    rows: int


class EnergyCounts(BaseModel):
    total_rows: int
    matched_rows: int
    unmatched_rows: int
    pending_rows: int
    unknown_rows: int
    unclassified_rows: int
    nev_rows: int
    match_rate: float | None
    reasons: list[ReasonCount]
    total_sales: int
    matched_sales: int
    weighted_rate: float | None
    missing_cells: int
    total_cells: int
    missing_rate: float | None


class MonthlyCoverage(EnergyCounts):
    month: str


class AffectedSeries(BaseModel):
    vehicle: str
    maker: str
    rows: int


class EnergyCoverage(EnergyCounts):
    monthly: list[MonthlyCoverage]
    missing_months: list[str]
    top_vehicles: list[AffectedSeries]


class RawFields(BaseModel):
    total_cells: int
    nonempty_cells: int
    missing_cells: int
    completeness_rate: float | None


class FieldQuality(RawFields):
    missing_rows: int
    missing_by_field: dict[CoreField, int]
    placeholder_maker_rows: int


class ImportStage(BaseModel):
    name: str
    source: str
    input_rows: int
    output_rows: int
    dropped_rows: int
    missing_by_field: dict[CoreField, int]
    invalid_month_rows: int
    invalid_sales_rows: int
    invalid_vehicle_rows: int
    maker_filled_rows: int


class Ingestion(BaseModel):
    stages: list[ImportStage]
    unavailable: list[str]


class LiveValidation(BaseModel):
    active_spec_count: int
    issue_spec_count: int
    evaluated_spec_count: int
    pass_rate: float | None
    isolated_sales_snapshots: int
    isolated_spec_pages: int
    scope: str


class HistoricalScope(BaseModel):
    applicable: bool
    may_checked_rows: int | None


class IssueRow(BaseModel):
    issue_note: str
    month: str
    maker: str
    vehicle: str
    vehicle_id: str | None
    rank: int | None
    sales: int | None
    energy_type: str
    reason_code: ReasonCode | None
    reason: str
    evidence: str
    included_in_nev: bool
    missing_fields: list[CoreField]


class IssueItem(IssueRow):
    members: list[IssueRow]


class IssuesResponse(BaseModel):
    version_key: str
    version_digest: str
    kind: IssueKind
    month: str | None
    maker: str
    q: str
    page: int
    page_size: int
    total: int
    items: list[IssueItem]


class Continuity(BaseModel):
    observed_months: int
    expected_months: int
    rate: float | None


class Anomaly(BaseModel):
    kind: IssueKind
    label: str
    rows: int
    sales: int
    impact: str
    rule: str
    groups: int | None


class ForecastEligibility(BaseModel):
    total_series: int
    nev_series: int
    ambiguous_series: int
    unique_series: int
    short_series: int
    stale_series: int
    forecast_series: int
    compare_series: int
    backtest_only_series: int
    unclassified_rows: int


class DataQualityResponse(BaseModel):
    continuity: Continuity
    anomalies: list[Anomaly]
    raw_fields: RawFields | None
    usability: ForecastEligibility
    coverage: EnergyCoverage
    field_quality: FieldQuality
    ingestion: Ingestion
    live_validation: LiveValidation
    history: HistoricalScope
    read_at: str
    last_update_at: str | None
    last_update_failed: bool
    sales_rows: int
    sales_months: int
    sales_start: str | None
    sales_end: str | None
    sales_vehicles: int
    sales_makers: int
    spec_rows: int
    specs_origin: str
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


class DatasetVersion(MarketProvenance):
    start: str | None
    end: str | None
    sales_rows: int
    spec_rows: int
    published_at: str | None
    accepted_at: str | None
    source: str
    spec_revision: str


class GovernanceRecord(BaseModel):
    key: str
    executed_at: str | None
    evidence_at: str | None
    scope: str
    issue: str
    checked: int | None
    corrected: int | None
    unit: str
    basis: str
    result: str
    source: str


class LatestUpdate(BaseModel):
    kind: str
    state: str
    finished: str | None


class VersionManagement(BaseModel):
    versions: list[DatasetVersion]
    version_diff: dict[str, Any]
    live_validation: LiveValidation
    last_task: LatestUpdate | None
    governance: list[GovernanceRecord]
