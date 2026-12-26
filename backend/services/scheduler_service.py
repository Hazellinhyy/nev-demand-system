from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Any, Dict

from fastapi import HTTPException

from ..collection.oweidata import CST
from ..core.database import db_conn
from ..repositories.task_repository import (
    get_scheduler_config,
    list_recent_task_runs,
    update_scheduler_config,
)
from ..repositories.user_repository import record_audit_log
from . import spec_service as spec_center
from . import update_worker as update_center
from .offline_sales import inbox_signature

_lifecycle = threading.Lock()
_tick_lock = threading.Lock()
_last_scan: tuple | None = None
_halt = threading.Event()
_worker: threading.Thread | None = None


def update_schedule(payload: dict, user: dict) -> Dict[str, Any]:
    enabled = payload.get("enabled")
    hours = payload.get("hours")
    if type(enabled) is not bool or type(hours) is not int or not 24 <= hours <= 8760:
        raise HTTPException(400, "更新周期需为 24 到 8760 之间的整数小时")
    mode = payload.get("update_mode")
    if "update_mode" in payload and mode not in ("auto", "online", "offline"):
        raise HTTPException(400, "更新方式应为自动、仅联网或仅离线")
    next_ts = time.time() + hours * 3600
    with db_conn() as c:
        update_scheduler_config(c, enabled, hours, next_ts, mode)
        mode = get_scheduler_config(c)["update_mode"]
        record_audit_log(
            actor_id=user["id"],
            actor_username=user["username"],
            action="update_center.schedule",
            target_type="ev_config",
            target_id="1",
            result="updated",
            detail=f"设置定时更新计划：enabled={enabled}, hours={hours}, mode={mode}",
            conn=c,
        )
    next_iso = (
        datetime.fromtimestamp(next_ts, tz=CST).isoformat(timespec="seconds") if enabled else None
    )
    return {"enabled": enabled, "hours": hours, "next_run_iso": next_iso, "update_mode": mode}


def get_schedule_summary(conn, recent_runs: list[dict] | None = None) -> Dict[str, Any]:
    cfg = get_scheduler_config(conn)
    enabled = bool(cfg.get("enabled"))
    next_run_raw = cfg.get("next_run") or 0
    next_iso = (
        datetime.fromtimestamp(float(next_run_raw), tz=CST).isoformat(timespec="seconds")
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
    global _last_scan
    # 先做低成本的到期检查。真正的计划复核和推进由统一启动入口负责。
    if update_center.LOCK.locked() or not _tick_lock.acquire(blocking=False):
        return
    try:
        with db_conn() as c:
            cfg = get_scheduler_config(c)
        due = cfg.get("next_run")
        if not cfg.get("enabled") or due is None:
            return
        offline = cfg["update_mode"] == "offline"
        early = due > time.time()
        signature = None
        if offline:
            # 文件复制到本机后无需等待一整天。仅离线模式可提前触发，保留原定期复查。
            try:
                files = inbox_signature()
            except (OSError, ValueError):
                files = (("unreadable",),)
            signature = (cfg["schedule_version"], files)
            if early and (not files or signature == _last_scan):
                _last_scan = signature
                return
        elif early:
            return
        try:
            if early:
                cfg["inbox_changed"] = True
            job = update_center.start("offline" if offline else "both", "定时任务", schedule=cfg)
            if job and offline:
                _last_scan = signature
        except HTTPException as exc:
            if exc.status_code == 409:
                return  # 检查空闲后由其他任务先取得锁，下次检查仍可执行。
            raise
    finally:
        _tick_lock.release()


def scheduler_loop() -> None:
    while not _halt.is_set():
        try:
            run_scheduler_tick()
        except Exception:
            logging.exception("定时检查未完成")
        _halt.wait(60)


def start_scheduler_worker() -> None:
    """同一进程内的重复启动只维护一个调度线程。"""
    global _worker, _last_scan
    with _lifecycle:
        if _worker is not None and _worker.is_alive():
            return
        _last_scan = None
        _halt.clear()
        worker = threading.Thread(target=scheduler_loop, name="nev-scheduler", daemon=True)
        worker.start()
        _worker = worker


def stop_scheduler_worker() -> None:
    global _worker
    with _lifecycle:
        _halt.set()
        spec_center.STOP_SWEEP.set()
        if _worker is not None:
            _worker.join(timeout=2)
            if not _worker.is_alive():
                _worker = None
