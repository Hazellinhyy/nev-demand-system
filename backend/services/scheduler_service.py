from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from threading import Event
from typing import Any, Dict

from fastapi import HTTPException

from ..collection.oweidata import CST
from ..core import config
from ..core.database import db_conn
from ..repositories.task_repository import (
    get_scheduler_config,
    get_task_run_by_id,
    list_recent_task_runs,
    update_scheduler_config,
)
from ..repositories.user_repository import record_audit_log
from . import desktop_updates
from . import spec_service as spec_center
from . import update_worker as update_center
from .auth_service import check_write_access
from .offline_sales import inbox_signature

_lifecycle = threading.Lock()
_tick_lock = threading.Lock()


@dataclass(frozen=True)
class _Scan:
    signature: tuple
    # 任务执行在线程中。保留编号到下一轮，不能把成功启动当成成功入库。
    pending: int | None = None
    retried: bool = False
    overdue: float | None = None


_last_scan: _Scan | None = None
_halt = Event()
_worker: threading.Thread | None = None


def update_schedule(payload: dict, user: dict) -> Dict[str, Any]:
    enabled = payload.get("enabled")
    hours = payload.get("hours")
    if type(enabled) is not bool or type(hours) is not int or not 24 <= hours <= 8760:
        raise HTTPException(400, "更新周期需为 24 到 8760 之间的整数小时")
    mode = payload.get("update_mode")
    if "update_mode" in payload and mode not in ("auto", "online", "offline"):
        raise HTTPException(400, "更新方式应为自动、仅联网或仅离线")
    expected = payload.get("schedule_version")
    if "schedule_version" in payload and (type(expected) is not int or expected < 0):
        raise HTTPException(400, "计划版本应为非负整数")
    with db_conn() as c:
        # 和调度线程、其他管理员串行写入。先取得写锁，再核对权限和表单读取时的版本。
        c.execute("BEGIN IMMEDIATE")
        operator = check_write_access(c, user)
        before = get_scheduler_config(c)
        if expected is not None and before["schedule_version"] != expected:
            raise HTTPException(409, "其他管理员已修改更新计划，请核对最新设置后再保存。")
        next_ts = time.time() + hours * 3600
        update_scheduler_config(c, enabled, hours, next_ts, mode)
        current = get_scheduler_config(c)
        mode = current["update_mode"]
        record_audit_log(
            actor_id=operator["id"],
            actor_username=operator["username"],
            action="update_center.schedule",
            target_type="ev_config",
            target_id="1",
            result="updated",
            detail=(
                f"更新计划 v{before['schedule_version']} → v{current['schedule_version']}，"
                f"启用 {bool(before['enabled'])} → {enabled}，周期 {before['hours']} → {hours} 小时，"
                f"方式 {before['update_mode']} → {mode}"
            ),
            conn=c,
        )
        if config.is_desktop():
            try:
                desktop_updates.save_plan(current)
            except (OSError, ValueError) as exc:
                raise HTTPException(503, "桌面更新计划保存失败，请检查缓存目录是否可写") from exc
    next_iso = (
        datetime.fromtimestamp(next_ts, tz=CST).isoformat(timespec="seconds") if enabled else None
    )
    return {
        "enabled": enabled,
        "hours": hours,
        "next_run_iso": next_iso,
        "update_mode": mode,
        "schedule_version": current["schedule_version"],
    }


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


def run_scheduler_tick(cancel: Event | None = None) -> None:
    global _last_scan
    # 先做低成本的到期检查。真正的计划复核和推进由统一启动入口负责。
    tick_lock = _tick_lock
    if update_center.LOCK.locked() or not tick_lock.acquire(blocking=False):
        return
    try:
        with db_conn() as c:
            cfg = get_scheduler_config(c)
        due = cfg.get("next_run")
        if not cfg.get("enabled") or due is None or (cancel is not None and cancel.is_set()):
            return
        early = due > time.time()
        mode = cfg["update_mode"]
        signature = None
        retry = arrived = False
        if mode in {"offline", "auto"}:
            try:
                files = inbox_signature()
            except (OSError, ValueError):
                files = (("unreadable",),)
            # 可移动设备可能在停机等待结束后才返回。旧线程不能再登记任务或覆盖新一轮扫描。
            if cancel is not None and cancel.is_set():
                return
            signature = (cfg["schedule_version"], files)
            previous = _last_scan
            changed = previous is None or previous.signature != signature
            if (
                previous
                and previous.pending
                and not previous.retried
                and previous.signature[0] == cfg["schedule_version"]
            ):
                with db_conn() as c:
                    prior = get_task_run_by_id(c, previous.pending)
                # 拷贝时断开、临时读错、入库后刷新失败仅自动重试一次。
                # 校验隔离等待包变动或定期复查，避免同一个坏包每分钟重复建任务。
                retry = bool(
                    prior and prior["state"] in {"失败", "中断"} and (not changed or not files)
                )
            arrived = bool(changed and files) or retry
            if early and not arrived:
                _last_scan = _Scan(signature)
                return
            if mode == "auto" and not early and previous and previous.overdue == due and not retry:
                # 在连续投递的情况下仍确保周期联网任务有机会执行。
                arrived = False
        elif early:
            return
        try:
            # 自动模式的到件任务始终独立执行离线步骤。恰逢到期时先入库，
            # 仍保留已到期的联网计划，下一轮单独记录网络检查结果。
            local = mode == "offline" or arrived
            schedule = dict(cfg)
            if early or (mode == "auto" and arrived):
                schedule["inbox_changed"] = True
            if cancel is not None and cancel.is_set():
                return
            # 默认桌面只更新月榜，不自动抓取在售配置页。显式部署沿用原计划。
            kind = "offline" if local else ("next" if config.is_desktop() else "both")
            job = update_center.start(kind, "定时任务", schedule=schedule, cancel=cancel)
            if cancel is not None and cancel.is_set():
                return
            if job and signature is not None:
                _last_scan = _Scan(
                    signature,
                    job["id"] if local else None,
                    retry,
                    due if not early and mode == "auto" and arrived else None,
                )
            if job and kind == "next":
                # 月榜已交给独立任务线程。任一来源空榜或报错不影响另一来源。
                try:
                    from .charging import refresh_charging

                    refresh_charging()
                except Exception:
                    logging.exception("充电月报检查未完成")
        except HTTPException as exc:
            if exc.status_code == 409:
                return  # 检查空闲后由其他任务先取得锁，下次检查仍可执行。
            raise
    finally:
        tick_lock.release()


def scheduler_loop(halt: Event) -> None:
    while not halt.is_set():
        try:
            run_scheduler_tick(halt)
        except Exception:
            logging.exception("定时检查未完成")
        halt.wait(60)


def start_scheduler_worker() -> None:
    """同一进程内的重复启动只维护一个调度线程。"""
    global _worker, _last_scan, _halt, _tick_lock
    with _lifecycle:
        if _worker is not None and _worker.is_alive():
            if not _halt.is_set():
                return
            # 旧设备扫描即使一直不返回，也不能占用新调度器的检查锁。
            _tick_lock = threading.Lock()
        _last_scan = None
        # 每轮独立持有退出信号。超时未退出的旧线程永远看不到恢复运行的信号。
        halt = Event()
        worker = threading.Thread(
            target=scheduler_loop, args=(halt,), name="nev-scheduler", daemon=True
        )
        worker.start()
        _halt = halt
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
