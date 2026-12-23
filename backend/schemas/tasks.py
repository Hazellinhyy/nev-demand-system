from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel


class TaskRunItem(BaseModel):
    id: int
    kind: Optional[str] = None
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
    enabled: bool
    hours: int
    next_run_iso: Optional[str] = None
