from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import HTTPException

from ..collection.oweidata import CST, FIELDS, SITE
from ..collection.sales_package import MAX_PACKAGE_BYTES, pending_delivery
from ..core.config import get_db_file
from ..core.database import db_conn
from ..db.migrator import DEFAULT_BACKUP_ROOT, get_migration_status
from ..domain.history_clean import EVIDENCE as HISTORY_CHECK
from ..domain.may_reconcile import EVIDENCE
from ..repositories.snapshot_repository import (
    get_verification_pair,
    list_snapshot_records,
    snapshot_record,
    snapshots_for_task,
)
from ..repositories.spec_repository import pages_for_task
from ..repositories.task_repository import (
    count_retries,
    get_recent_task_errors,
    get_task_run_by_id,
    has_running_sweep,
    list_recent_task_runs,
)
from ..repositories.user_repository import record_audit_log
from ..verification.audit import (
    compare,
    comparison_csv,
    csv_data,
    match_models,
    stats,
    verify_snapshot,
)
from . import market_service as market
from . import sales_publication as publication
from . import spec_service as sc
from . import update_worker as uc
from .auth_service import check_write_access
from .offline_sales import inbox
from .scheduler_service import get_schedule_summary


def stage_sales_package(data: bytes, user: dict) -> dict:
    if len(data) > MAX_PACKAGE_BYTES:
        raise HTTPException(413, "单个离线包不能超过 8 MiB")
    try:
        directory = inbox()
        with db_conn() as conn:
            with pending_delivery(directory, data) as result:
                # 文件解析和临时写入完成后才获取写锁，审核失败时月包不可被扫描。
                conn.execute("BEGIN IMMEDIATE")
                actor = check_write_access(conn, user)
                record_audit_log(
                    actor_id=actor["id"],
                    actor_username=actor["username"],
                    action="update_center.stage_package",
                    target_type="sales_package",
                    target_id=result["month"],
                    result="staged" if result["created"] else "duplicate",
                    detail=result["name"],
                    conn=conn,
                )
            try:
                conn.commit()
            except sqlite3.Error:
                if result["created"]:
                    (directory / result["name"]).unlink(missing_ok=True)
                raise
        return result
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(500, "写入离线包失败，请检查目录权限与可用空间") from exc


def get_update_center_summary() -> Dict[str, Any]:
    with db_conn() as c:
        jobs = list_recent_task_runs(c, limit=30)
        cfg = get_schedule_summary(c, jobs)
        items = list_snapshot_records(c, stats)
        gate = publication.verdict(c)
        params_summary = sc.summary(c)
        next_cap = publication.next_month(c)
        oct_snap, may_snap = get_verification_pair(c)

    specs_df = market.get_specs_df()
    # 同时提供原有字段 (items, jobs, gate, parameters) 与前端扩展别名 (snapshots, runs, october, may, autohome)
    oct_info = (
        {
            "month": oct_snap.get("month"),
            "pass": verify_snapshot(oct_snap, "2026-10")["status"] == "verified",
            "rows": len(oct_snap.get("rows", [])),
            "pages": len(oct_snap.get("pages", [])),
        }
        if oct_snap
        else None
    )
    may_info = (
        {
            "month": may_snap.get("month"),
            "model_exact": gate.get("model_equal"),
            "reconciled_match": gate.get("sales_equal"),
        }
        if may_snap
        else None
    )
    autohome_info = {
        "approved_series": params_summary.get("checked", 0),
        "approved_specs": params_summary.get("active", 0),
        "flagged_pages": sum(
            1 for x in params_summary.get("items", []) if x.get("status") == "异常隔离"
        ),
        "clean_rows": int(len(specs_df)),
        "clean_cols": params_summary.get("columns", 1689),
    }
    snapshots_alias = [
        {
            **it,
            "observed_at": it.get("last"),
            "rows": it.get("count", 0),
            "check": {"reason": it.get("note")},
        }
        for it in items
    ]
    from .offline_sales import inventory

    try:
        offline = inventory()
    except (ValueError, OSError):
        offline = {"error": "无法读取本机离线包目录，请检查路径和访问权限。"}
    return dict(
        offline=offline,
        config=cfg,
        parameters=params_summary,
        autohome=autohome_info,
        gate=gate,
        gate_reason=gate.get("reason", ""),
        october=oct_info,
        may=may_info,
        source=SITE,
        items=items,
        snapshots=snapshots_alias,
        jobs=jobs,
        runs=jobs,
        next_capture=next_cap,
        policy="自动校验入库",
        busy=uc.LOCK.locked(),
        current=datetime.now(CST).strftime("%Y-%m"),
        versions=market.get_versions(),
    )


def get_task_detail(task_id: int) -> Dict[str, Any]:
    with db_conn() as c:
        # 任务状态、销量和配置快照读同一个 SQLite 版本。
        c.execute("BEGIN")
        task = get_task_run_by_id(c, task_id)
        if not task:
            raise HTTPException(404, "采集任务记录不存在")

        retry_count = count_retries(c, task_id)
        related_spec_pages = pages_for_task(c, task_id)
        related_snapshots: List[Dict[str, Any]] = []
        retry_logs: List[Dict[str, Any]] = []

        for r in snapshots_for_task(c, task_id):
            body_obj = json.loads(r["body"] or "{}")
            snap_retries = body_obj.get("retries", []) + body_obj.get("page_retries", [])
            retry_logs.extend(snap_retries)
            related_snapshots.append(
                {
                    "id": r["id"],
                    "task_id": r["task_id"],
                    "month": r["month"],
                    "state": r["state"],
                    "origin": r["origin"],
                    "created": r["created"],
                    "note": r["note"],
                    "row_count": len(body_obj.get("rows", [])),
                }
            )

    supported_actions: List[str] = []
    if task.get("state") == "运行中" and task.get("kind") in ("sweep", "full"):
        supported_actions.append("stop")
    if task.get("can_resume"):
        supported_actions.append("resume")
    if task.get("can_retry"):
        supported_actions.append("retry")

    return {
        "task": task,
        "related_snapshots": related_snapshots,
        "retry_count": retry_count,
        "related_spec_pages": related_spec_pages,
        "retry_attempts_logged": len(retry_logs),
        "retry_logs": retry_logs,
        "supported_actions": supported_actions,
    }


def retry_or_resume_task(task_id: int, user: dict) -> Dict[str, Any]:
    with db_conn() as c:
        task = get_task_run_by_id(c, task_id)
    if not task:
        raise HTTPException(404, "待重试或续跑的任务不存在")
    if task.get("state") == "运行中":
        raise HTTPException(409, "该任务仍在运行中")
    kind = task["kind"]
    if not (task["can_retry"] or task["can_resume"]):
        if task["params"] is None:
            raise HTTPException(409, "缺少可靠的原任务参数，请重新指定参数创建任务")
        raise HTTPException(409, "当前任务状态不支持重试或续跑")
    if kind == "research":
        from .research_assets import sync_release

        res = sync_release(user, parent_task_id=task_id)
    elif kind == "research_fetch":
        from .research_assets import retry_collection

        res = retry_collection(user, task_id)
    else:
        params = task["params"]
        res = uc.start(
            kind,
            user["username"],
            sid=params["sid"],
            limit=params["limit"],
            parent_task_id=task_id,
        )
    record_audit_log(
        actor_id=user["id"],
        actor_username=user["username"],
        action=f"update_center.retry.{kind}",
        target_type="ev_run",
        target_id=str(res.get("id", "")),
        result="completed" if kind.startswith("research") else "running",
        detail=f"基于历史任务 #{task_id} ({kind}) 触发重试/续跑 -> 新任务 #{res.get('id')}",
    )
    return {
        **res,
        "retried_from": task_id,
        "kind": kind,
    }


def get_system_runtime_status() -> Dict[str, Any]:
    db_file = get_db_file()
    sqlite_ok = False
    sqlite_ver = sqlite3.sqlite_version
    recent_tasks: List[Dict[str, Any]] = []
    recent_errors: List[Dict[str, Any]] = []
    sched_info: Dict[str, Any] = {}

    try:
        with db_conn() as c:
            c.execute("SELECT 1").fetchone()
            sqlite_ok = True
            recent_tasks = list_recent_task_runs(c, limit=10)
            sched_info = get_schedule_summary(c, recent_tasks)
            recent_errors = get_recent_task_errors(c, limit=10)
    except Exception:
        sqlite_ok = False

    mig_status = get_migration_status(db_file) if sqlite_ok else {}
    db_size = int(db_file.stat().st_size) if db_file.is_file() else 0
    try:
        disk_free: Optional[int] = int(shutil.disk_usage(db_file.parent).free)
    except Exception:
        disk_free = None

    backups = (
        sorted(DEFAULT_BACKUP_ROOT.glob("*_*"), reverse=True)
        if DEFAULT_BACKUP_ROOT.is_dir()
        else []
    )
    latest_backup = backups[0].name if backups else None

    return {
        "api_health": "ok" if sqlite_ok else "degraded",
        "sqlite_connected": sqlite_ok,
        "sqlite_version": sqlite_ver,
        "schema_version": mig_status.get("current_version"),
        "db_file_size_bytes": db_size,
        "disk_free_bytes": disk_free,
        "backup_count": len(backups),
        "latest_backup": latest_backup,
        "busy": uc.LOCK.locked(),
        "scheduler": sched_info,
        "active_data_version": market.data_label(),
        "versions": market.get_versions(),
        "recent_tasks": recent_tasks,
        "recent_errors": recent_errors,
    }


def run_task(kind: str, sid: str | None, limit: int, user: dict) -> dict:
    result = uc.start(kind, user["username"], sid, limit)
    record_audit_log(
        actor_id=user["id"],
        actor_username=user["username"],
        action=f"update_center.run.{kind}",
        target_type="ev_run",
        target_id=str(result.get("id", "")),
        result="running",
        detail=f"触发数据更新任务 kind={kind}, sid={sid}, limit={limit}",
    )
    return result


def stop_sweep(user: dict) -> dict:
    with db_conn() as c:
        if not has_running_sweep(c):
            raise HTTPException(409, "没有进行中的目录补采")
    sc.STOP_SWEEP.set()
    record_audit_log(
        actor_id=user["id"],
        actor_username=user["username"],
        action="update_center.stop_sweep",
        target_type="ev_run",
        target_id="sweep",
        result="stopping",
        detail="请求停止当前目录补采任务",
    )
    return {"message": "当前页面处理完即停止，保留已完成记录"}


def comparison_file(mode: str) -> tuple[bytes, str]:
    with db_conn() as c:
        _, may = get_verification_pair(c)
    if not may:
        raise HTTPException(409, "缺少对照月份的销量样本")
    if mode == "release":
        return (EVIDENCE / "五月84条逐行核验.csv").read_bytes(), "may_review.csv"
    if mode == "model":
        header = ["原表" + k for k in FIELDS] + ["网页" + k for k in FIELDS] + ["匹配状态"]
        return csv_data([header] + match_models(may["rows"])), "may_by_model.csv"
    return comparison_csv(compare(may["rows"])), "may_by_rank.csv"


def _snapshot_for_replay(idx: int) -> tuple[dict, str]:
    # 目标月份来自独立列。复核与导出读取同一条记录，避免重新查询时内容已变。
    with db_conn() as c:
        row = snapshot_record(c, idx)
    if not row:
        raise HTTPException(404, "快照不存在")
    try:
        data = json.loads(row["body"] or "{}")
    except (ValueError, TypeError):
        data = {}
    return data if isinstance(data, dict) else {}, row["month"] or ""


def snapshot_export(idx: int, fmt: str) -> dict | tuple[bytes, str]:
    data, month = _snapshot_for_replay(idx)
    if fmt not in ("json", "csv", "package"):
        raise HTTPException(400, "快照只支持 CSV、JSON 或离线包")
    if fmt == "json":
        if not data:
            raise HTTPException(409, "快照原文缺失或无法解析")
        return data
    if verify_snapshot(data, month)["status"] != "verified":
        raise HTTPException(409, "缺少经过核验的整月销量，请下载 JSON 检查原始凭据")
    if fmt == "package":
        from ..collection.sales_package import PACKAGE_SUFFIX, pack_snapshot

        try:
            return pack_snapshot(data), month + PACKAGE_SUFFIX
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    return csv_data([FIELDS] + data["rows"]), month + ".csv"


def verify_sales_snapshot(idx: int) -> dict:
    data, month = _snapshot_for_replay(idx)
    return verify_snapshot(data, month)


def history_csv(nev_only: bool = False) -> bytes:
    current = market.get_extended_sales()
    rows = publication.published_rows()
    if not nev_only:
        return csv_data([FIELDS] + rows)
    keys = list(zip(current.month.dt.strftime("%Y-%m"), current["rank"]))
    if len(keys) != len(rows) or any(
        tuple(row[:2]) != key or row[3] != vol for row, key, vol in zip(rows, keys, current.sales)
    ):
        raise HTTPException(409, "数据版本正在切换，请稍后重新导出")
    selected = [row for row, ok in zip(rows, current.energy_type.isin(market.NEV_TYPES)) if ok]
    return csv_data([FIELDS] + selected)


_REVIEW_FILES = {
    "groups": HISTORY_CHECK / "53组核验明细.csv",
    "high": HISTORY_CHECK.parent / "high_sales" / "45条高值核验.csv",
    "six": HISTORY_CHECK.parent / "high_sales" / "六车型逐月核验.csv",
    "audited": HISTORY_CHECK.parent / "high_sales" / "全部销量复核明细.csv",
}


def review_csv(name: str) -> bytes:
    if not market.is_using_teacher():
        raise HTTPException(409, "需要原始工作簿")
    return _REVIEW_FILES[name].read_bytes()
