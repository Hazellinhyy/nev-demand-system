from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


def task_parameters(kind: str, sid: str | None, limit: int) -> dict[str, Any]:
    """创建与重放共用同一套校验，历史记录中的缺失字段不能套用默认值。"""
    if sid is not None and (
        kind != "specs" or not isinstance(sid, str) or not re.fullmatch("[1-9][0-9]{0,6}", sid)
    ):
        raise ValueError("请指定有效车系编号")
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("每批限 1 到 50 个车系")
    if kind not in (
        "verify",
        "offline",
        "next",
        "both",
        "specs",
        "catalog",
        "sweep",
        "full",
        "transfer",
    ):
        raise ValueError("任务类型错误")
    return {"kind": kind, "sid": sid, "limit": limit}


class TaskRunItem(BaseModel):
    id: int
    kind: Optional[str] = None
    params: dict[str, Any] | None = None
    snapshot_link_status: Literal["legacy_unknown", "recorded"] = "legacy_unknown"
    parent_task_id: int | None = None
    trigger_source: Literal["manual", "retry", "scheduled"] | None = None
    targets: list[str] | None = None
    completed: list[str] = Field(default_factory=list)
    context: dict[str, Any] = Field(default_factory=dict)
    label: Optional[str] = None
    source: Optional[str] = None
    impact_scope: Optional[str] = None
    actor: Optional[str] = None
    created_at: Optional[str] = None
    started: Optional[str] = None
    finished: Optional[str] = None
    state: str
    message: Optional[str] = None
    progress_step: Optional[str] = None
    result_summary: Optional[str] = None
    error_detail: Optional[str] = None
    can_retry: bool = False
    can_resume: bool = False


class TaskDetailResponse(BaseModel):
    task: TaskRunItem
    related_snapshots: List[Dict[str, Any]] = []
    related_spec_pages: List[Dict[str, Any]] = []
    retry_count: int = 0
    retry_attempts_logged: int = 0
    retry_logs: List[Dict[str, Any]] = []
    supported_actions: List[str] = []


class SystemStatusResponse(BaseModel):
    api_health: str
    sqlite_connected: bool
    sqlite_version: str
    schema_version: Optional[str] = None
    db_file_size_bytes: int
    disk_free_bytes: Optional[int] = None
    backup_count: int = 0
    latest_backup: Optional[str] = None
    busy: bool
    scheduler: Dict[str, Any]
    active_data_version: str
    versions: Dict[str, Any]
    recent_tasks: List[TaskRunItem]
    recent_errors: List[TaskRunItem]


class ScheduleUpdateResponse(BaseModel):
    schedule_version: int
    update_mode: Literal["auto", "offline", "online"]
    enabled: bool
    hours: int
    next_run_iso: Optional[str] = None


class SalesVerificationResponse(BaseModel):
    month: str
    status: Literal["verified", "unpublished", "failed"]
    message: str
    row_count: int
    page_count: int
    sales: int | None
    sha256: str | None
    source: str
    observed_at: str | None
    evidence: Literal["visible_cells", "row_hashes", "empty_notice", "none"]
