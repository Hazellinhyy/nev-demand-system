from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Body, Depends

from ...schemas.tasks import (
    SystemStatusResponse,
    TaskDetailResponse,
)
from ...services.scheduler_service import update_schedule
from ...services.update_service import (
    get_system_runtime_status,
    get_task_detail,
    get_update_center_summary,
    retry_or_resume_task,
)
from ..dependencies import require_admin

router = APIRouter(tags=["update_center"])
ADMIN = Depends(require_admin)


@router.get(
    "/api/update-center/tasks/{task_id}", response_model=TaskDetailResponse
)
def task_detail_endpoint(task_id: int, user=ADMIN):
    return get_task_detail(task_id)


@router.post("/api/update-center/tasks/{task_id}/retry")
def retry_task_endpoint(task_id: int, user=ADMIN):
    return retry_or_resume_task(task_id, user)


@router.get(
    "/api/update-center/system-status", response_model=SystemStatusResponse
)
def system_status_endpoint(user=ADMIN):
    return get_system_runtime_status()


__all__ = [
    "get_system_runtime_status",
    "get_task_detail",
    "get_update_center_summary",
    "retry_or_resume_task",
    "router",
    "system_status_endpoint",
    "task_detail_endpoint",
    "update_schedule",
]
