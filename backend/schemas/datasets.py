from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel


class DatasetQualityReport(BaseModel):
    non_null_rate: float | None
    missing_cells: int | None
    duplicate_rows: int | None
    column_count: int
    sample_rows_checked: int
    field_mapping_ready: bool
    matched_standard_fields: List[str]
    missing_standard_fields: List[str]
    switch_approval_status: str


class DatasetItem(BaseModel):
    id: int
    original_name: str
    file_type: str
    size_bytes: int
    uploaded_at: str
    row_count: Optional[int] = None
    status: str
    uploaded_by: int
    username: Optional[str] = None
    uploader: Optional[str] = None
    sha256: Optional[str] = None
    version: Optional[str] = None
    source_type: str = "上传归档"
    usage_scope: str = "上传归档待字段映射，不自动覆盖系统基线分析数据源"
    columns: List[str] = []
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[str] = None


class SystemAssetItem(BaseModel):
    asset_key: str
    name: str
    source_type: str
    file_type: str
    version: str
    updated_at: str | None
    size_bytes: int | None
    unit: str
    row_count: int
    time_range: str
    status: str
    sha256: str | None
    usage_scope: str


class DatasetsListResponse(BaseModel):
    items: List[Dict[str, Any]]
    system_assets: List[SystemAssetItem] = []
    active_sources: List[str]
    source_categories: Dict[str, str]
    note: str


class DatasetDetailResponse(BaseModel):
    verified: bool
    id: int
    original_name: str
    source_type: str
    file_type: str
    version: str
    encoding: str
    size_bytes: int
    row_count: int
    time_range: str
    uploaded_at: str
    uploader: str
    status: str
    sha256: str
    columns: List[str]
    source_description: str
    usage_scope: str
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[str] = None
    quality_report: DatasetQualityReport


class DatasetUploadResponse(BaseModel):
    id: int
    filename: str
    original_name: str
    file_type: str
    size_bytes: int
    rows: Optional[int] = None
    row_count: Optional[int] = None
    columns: List[str]
    sha256: str
    version: Optional[str] = None
    encoding: Optional[str] = None
    time_range: Optional[str] = None
    source_type: str
    usage_note: str
    status: str


class DatasetReviewResponse(BaseModel):
    id: int
    status: str
    source_type: str
    note: str


class DatasetDeleteResponse(BaseModel):
    deleted: int
    cleanup_pending: bool
