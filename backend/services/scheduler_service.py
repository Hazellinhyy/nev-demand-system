from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Any, Dict

from fastapi import HTTPException

from .. import spec_center, update_center
from ..core.database import db_conn
from ..oweidata import CST
from ..repositories.task_repository import (
    claim_due_schedule,
    get_scheduler_config,
    list_recent_task_runs,
    update_scheduler_config,
)
from ..repositories.user_repository import record_audit_log

_lifecycle = threading.Lock()
_halt = threading.Event()
_worker: threading.Thread | None = None


def update_schedule(payload: dict, user: dict) -> Dict[str, Any]:
    enabled = payload.get("enabled")
    hours = payload.get("hours")
    if type(enabled) != bool or type(hours) != int or not 24 <= hours <= 8760:
        raise HTTPException(400, "更新周期需为 24 到 8760 之间的整数小时")
    next_ts = time.time() + hours * 3600
    with db_conn() as c:
        update_scheduler_config(c, enabled, hours, next_ts)
    record_audit_log(
        actor_id=user["id"],
        actor_username=user["username"],
        action="update_center.schedule",
        target_type="ev_config",
        target_id="1",
        result="updated",
        detail=f"设置定时更新计划：enabled={enabled}, hours={hours}",
    )
    next_iso = (
        datetime.fromtimestamp(next_ts, tz=CST).isoformat(timespec="seconds")
        if enabled
        else None
    )
    return {"enabled": enabled, "hours": hours, "next_run_iso": next_iso}


def get_schedule_summary(conn, recent_runs: list[dict] | None = None) -> Dict[str, Any]:
    cfg = get_scheduler_config(conn)
    enabled = bool(cfg.get("enabled"))
    next_run_raw = cfg.get("next_run") or 0
    next_iso = (
        datetime.fromtimestamp(float(next_run_raw), tz=CST).isoformat(
            timespec="seconds"
        )
        if enabled and float(next_run_raw) > 0
        else None
    )
    if recent_runs is None:
        recent_runs = list_recent_task_runs(conn, limit=1)
    latest_run = recent_runs[0] if recent_runs else None
    return {
        **cfg,
        "enabled": enabled,
        "next_run_iso": next_iso,
        "last_task_state": latest_run.get("state") if latest_run else None,
        "last_task_summary": latest_run.get("result_summary") if latest_run else None,
        "last_task_finished": latest_run.get("finished") if latest_run else None,
    }


def run_scheduler_tick() -> None:
    if update_center.LOCK.locked():
        return
    with db_conn() as c:
        if not claim_due_schedule(c, time.time()):
            return
    update_center.start("both", "定时任务")


def scheduler_loop() -> None:
    while not _halt.is_set():
        try:
            run_scheduler_tick()
        except Exception:
            logging.exception("定时检查未完成")
        _halt.wait(60)


def start_scheduler_worker() -> None:
    """同一进程内的重复启动只维护一个调度线程。"""
    global _worker
    with _lifecycle:
        if _worker is not None and _worker.is_alive():
            return
        _halt.clear()
        _worker = threading.Thread(target=scheduler_loop, name="nev-scheduler", daemon=True)
        _worker.start()


def stop_scheduler_worker() -> None:
    global _worker
    with _lifecycle:
        _halt.set()
        spec_center.STOP_SWEEP.set()
        if _worker is not None:
            _worker.join(timeout=2)
            if not _worker.is_alive():
                _worker = None
