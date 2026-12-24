from __future__ import annotations

import json
import shutil
import sqlite3
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import HTTPException

from ..core.config import get_db_file
from ..core.database import db_conn
from ..db.migrator import DEFAULT_BACKUP_ROOT, get_migration_status
from ..oweidata import CST, SITE
from ..repositories.task_repository import (
    get_recent_task_errors,
    get_task_run_by_id,
    list_recent_task_runs,
)
from ..repositories.user_repository import record_audit_log
from .market_service import data_label, get_specs_df, get_versions
from .scheduler_service import get_schedule_summary


def _uc():
    return sys.modules.get("backend.update_center")


def get_update_center_summary() -> Dict[str, Any]:
    from .. import spec_center as sc
    uc = _uc()
    with db_conn() as c:
        cfg = get_schedule_summary(c)
        jobs = list_recent_task_runs(c, limit=30)
        items = uc.records(c)
        gate = uc.verdict(c)
        params_summary = sc.summary(c)
        next_cap = uc.next_month(c)
        oct_snap, may_snap = uc.pair(c)

    specs_df = get_specs_df()
    # 同时提供原有字段 (items, jobs, gate, parameters) 与前端扩展别名 (snapshots, runs, october, may, autohome)
    oct_info = (
        {
            "pass": bool(oct_snap.get("complete")) and len(oct_snap.get("rows", [])) == 629,
            "rows": len(oct_snap.get("rows", [])),
            "pages": len(oct_snap.get("pages", [])),
        }
        if oct_snap
        else None
    )
    may_info = (
        {
            "model_exact": gate.get("model_equal", 0),
            "reconciled_match": gate.get("sales_equal", 0),
        }
        if may_snap
        else None
    )
    autohome_info = {
        "approved_series": params_summary.get("checked", 0),
        "approved_specs": params_summary.get("active", 0),
        "flagged_pages": sum(
            1
            for x in params_summary.get("items", [])
            if x.get("status") == "异常隔离"
        ),
        "clean_rows": int(len(specs_df)),
        "clean_cols": params_summary.get("columns", 1689),
    }
    snapshots_alias = [
        {
            **it,
            "rows": it.get("count", 0),
            "check": {"reason": it.get("note")},
        }
        for it in items
    ]
    return dict(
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
        versions=get_versions(),
    )


def get_task_detail(task_id: int) -> Dict[str, Any]:
    with db_conn() as c:
        task = get_task_run_by_id(c, task_id)
        if not task:
            raise HTTPException(404, "采集任务记录不存在")

        actor = task.get("actor") or ""
        started = str(task.get("started") or "")
        finished = str(task.get("finished") or "9999-12-31T23:59:59")
        related_snapshots: List[Dict[str, Any]] = []
        retry_logs: List[Dict[str, Any]] = []

        for r in c.execute(
            "SELECT id, month, state, origin, created, note, body FROM ev_snapshots WHERE origin=? ORDER BY id DESC LIMIT 10",
            (actor,),
        ).fetchall():
            created = str(r["created"] or "")
            if started and created and not (started <= created <= finished):
                continue
            body_obj = json.loads(r["body"] or "{}")
            snap_retries = body_obj.get("retries", []) + body_obj.get(
                "page_retries", []
            )
            retry_logs.extend(snap_retries)
            related_snapshots.append(
                {
                    "id": r["id"],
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
        "retry_attempts_logged": len(retry_logs),
        "retry_logs": retry_logs,
        "supported_actions": supported_actions,
    }


def retry_or_resume_task(task_id: int, user: dict) -> Dict[str, Any]:
    uc = _uc()
    with db_conn() as c:
        task = get_task_run_by_id(c, task_id)
    if not task:
        raise HTTPException(404, "待重试或续跑的任务不存在")
    if task.get("state") == "运行中":
        raise HTTPException(409, "该任务仍在运行中")
    kind = str(task.get("kind") or "next")
    if kind == "research":
        from .research_assets import sync_release
        res = sync_release(user)
    elif kind == "research_fetch":
        from .research_assets import retry_collection
        res = retry_collection(user, task_id)
    else:
        res = uc.start(kind, user["username"])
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
    uc = _uc()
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
            sched_info = get_schedule_summary(c)
            recent_tasks = list_recent_task_runs(c, limit=10)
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
        "busy": bool(uc.LOCK.locked()) if uc else False,
        "scheduler": sched_info,
        "active_data_version": data_label(),
        "versions": get_versions(),
        "recent_tasks": recent_tasks,
        "recent_errors": recent_errors,
    }
