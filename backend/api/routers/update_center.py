"""管理员更新任务、调度及销量快照下载。"""

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import Response

from ...schemas.tasks import (
    SalesVerificationResponse,
    ScheduleUpdateResponse,
    SystemStatusResponse,
    TaskDetailResponse,
)
from ...services import update_service as service
from ...services.scheduler_service import update_schedule
from ..dependencies import require_admin

router = APIRouter(prefix="/api/update-center")
ADMIN = Depends(require_admin)


@router.get("/tasks/{task_id}", response_model=TaskDetailResponse, tags=["update_center"])
def task_detail_endpoint(task_id: int, user=ADMIN):
    return service.get_task_detail(task_id)


@router.post("/tasks/{task_id}/retry", tags=["update_center"])
def retry_task_endpoint(task_id: int, user=ADMIN):
    return service.retry_or_resume_task(task_id, user)


@router.get("/system-status", response_model=SystemStatusResponse, tags=["update_center"])
def system_status_endpoint(user=ADMIN):
    return service.get_system_runtime_status()


@router.get("/summary")
def summary(user=ADMIN):
    return service.get_update_center_summary()


@router.post("/run/{kind}")
def run(kind: str, sid: str | None = None, limit: int = 8, user=ADMIN):
    return service.run_task(kind, sid, limit, user)


@router.post("/stop-sweep")
def stop_sweep(user=ADMIN):
    return service.stop_sweep(user)


@router.patch("/schedule", response_model=ScheduleUpdateResponse)
def schedule(payload: dict, user=ADMIN):
    return update_schedule(payload, user)


def _download(body: bytes, name: str) -> Response:
    return Response(
        body,
        media_type="application/json" if name.endswith(".json") else "text/csv",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.post("/offline-packages")
def stage_sales_package(file: UploadFile, user=ADMIN):
    from ...collection.sales_package import MAX_PACKAGE_BYTES
    from ...repositories.user_repository import record_audit_log
    from ...services.offline_sales import stage_package

    data = file.file.read(MAX_PACKAGE_BYTES + 1)
    if len(data) > MAX_PACKAGE_BYTES:
        raise HTTPException(413, "单个离线包不能超过 8 MiB")
    try:
        result = stage_package(data)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(500, "写入离线包失败，请检查目录权限与可用空间") from exc
    record_audit_log(
        actor_id=user["id"],
        actor_username=user["username"],
        action="update_center.stage_package",
        target_type="sales_package",
        target_id=result["month"],
        result="staged" if result["created"] else "duplicate",
        detail=result["name"],
    )
    return result


@router.get("/compare.csv")
def diff_export(mode: str = "rank", user=ADMIN):
    return _download(*service.comparison_file(mode))


@router.get("/snapshots/{idx}")
def export(idx: int, fmt: str = "csv", user=ADMIN):
    data = service.snapshot_export(idx, fmt)
    if fmt == "json":
        return data
    return _download(*data)


@router.get("/snapshots/{idx}/verify", response_model=SalesVerificationResponse)
def verify_snapshot(idx: int, user=ADMIN):
    """只读复核已有销量快照的来源与逐页证据，校验通过不代表已入库。"""
    return service.verify_sales_snapshot(idx)


@router.get("/history.csv")
def history_export(user=ADMIN):
    return _download(service.history_csv(), "validated_history.csv")


@router.get("/nev-history.csv")
def nev_history_export(user=ADMIN):
    """保留七列与全榜位置。依据当前自动更新版实际入模候选筛选，禁止跨版本混读。"""
    return _download(service.history_csv(nev_only=True), "nev_history.csv")


@router.get("/historical-groups.csv")
def groups_export(user=ADMIN):
    return _download(service.review_csv("groups"), "historical_groups.csv")


@router.get("/high-sales.csv")
def high_export(user=ADMIN):
    return _download(service.review_csv("high"), "high_sales.csv")


@router.get("/six-models.csv")
def six_export(user=ADMIN):
    return _download(service.review_csv("six"), "six_models.csv")


@router.get("/audited-sales.csv")
def audited_sales_export(user=ADMIN):
    return _download(service.review_csv("audited"), "audited_sales.csv")
