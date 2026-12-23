from __future__ import annotations

from typing import Dict, List, Optional

from pydantic import BaseModel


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
    source_type: str = "上传归档"
    usage_scope: str = "上传归档待字段映射，不自动覆盖系统基线分析数据源"
    columns: List[str] = []
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[str] = None


class DatasetsListResponse(BaseModel):
    items: List[Dict[str, object]]
    active_sources: List[str]
    source_categories: Dict[str, str]
    note: str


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
