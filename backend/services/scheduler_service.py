from __future__ import annotations

import logging
import sys
import threading
import time
from datetime import datetime
from typing import Any, Dict

from fastapi import HTTPException

from ..core.database import db_conn
from ..oweidata import CST
from ..repositories.task_repository import (
    get_scheduler_config,
    list_recent_task_runs,
    update_scheduler_config,
)
from ..repositories.user_repository import record_audit_log


def _uc():
    return sys.modules.get("backend.update_center")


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


def get_schedule_summary(conn) -> Dict[str, Any]:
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
    uc = _uc()
    lock = getattr(uc, "LOCK")
    start_fn = getattr(uc, "start")
    with db_conn() as c:
        cfg = c.execute("SELECT * FROM ev_config").fetchone()
        if not cfg["enabled"] or cfg["next_run"] > time.time() or lock.locked():
            return
        c.execute(
            "UPDATE ev_config SET next_run=?",
            (time.time() + cfg["hours"] * 3600,),
        )
    start_fn("both", "定时任务")


def scheduler_loop() -> None:
    uc = _uc()
    halt_event = getattr(uc, "HALT")
    while not halt_event.is_set():
        try:
            tick_fn = getattr(uc, "tick", run_scheduler_tick)
            tick_fn()
        except Exception:
            logging.exception("定时检查未完成")
        halt_event.wait(60)


def start_scheduler_worker() -> None:
    uc = _uc()
    if uc is None:
        return
    uc.HALT.clear()
    uc.WORKER = threading.Thread(target=scheduler_loop, daemon=True)
    uc.WORKER.start()


def stop_scheduler_worker() -> None:
    from .. import spec_center as sc
    uc = _uc()
    if uc is None:
        return
    uc.HALT.set()
    sc.STOP_SWEEP.set()
    if uc.WORKER:
        uc.WORKER.join(timeout=2)
