"""桌面体验库重启时只恢复更新计划、公开月榜和最近一次检查的简要状态。"""

import logging
import sqlite3
import tempfile
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..collection.oweidata import CST, now
from ..collection.sales_package import PACKAGE_SUFFIX, pack_snapshot, read_package, unpack_snapshot
from ..core import config
from ..repositories.task_repository import SchedulerConfig, update_scheduler_config
from .sales_publication import add_snapshot, ingest_months, next_month


class _Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    enabled: bool = True
    hours: int = Field(default=24, ge=24, le=8760)
    update_mode: Literal["auto", "online", "offline"] = "auto"
    next_run: float = Field(default_factory=time.time, gt=0, lt=253402214400)


class _Check(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    finished: str
    month: str | None = Field(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$")
    state: Literal["暂无数据", "已入库", "失败", "异常隔离", "部分失败", "已是最新"]


def _path(name: str) -> Path:
    directory = config.desktop_dir()
    if directory.is_symlink():
        raise ValueError("桌面更新目录不能是符号链接")
    return directory / name


def _write(name: str, data: bytes) -> None:
    """在同一目录完整落盘后原子替换，不覆盖其他文件或保留半包。"""
    path = _path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            temp.write(data)
        Path(temp.name).replace(path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def save_plan(cfg: SchedulerConfig) -> None:
    """调用方持有配置写锁。仅复制偏好和下次检查时间，不带临时库主键。"""
    plan = _Plan.model_validate(
        {
            "enabled": bool(cfg["enabled"]),
            "hours": cfg["hours"],
            "update_mode": cfg["update_mode"],
            "next_run": cfg["next_run"],
        }
    )
    _write("plan.json", plan.model_dump_json().encode())


def record_check(month: str | None, state: str) -> None:
    try:
        check = _Check.model_validate({"finished": now(), "month": month, "state": state})
        _write("sales-check.json", check.model_dump_json().encode())
    except (OSError, ValueError):
        logging.exception("未保存桌面月榜检查状态")


def last_check() -> dict | None:
    if not config.is_desktop():
        return None
    try:
        check = _Check.model_validate_json(read_package(_path("sales-check.json")))
        stamp = datetime.fromisoformat(check.finished)
        if stamp.tzinfo != CST or stamp > datetime.now(CST):
            return None
        return check.model_dump()
    except (OSError, ValueError, OverflowError):
        return None


def cache_published(snapshot: Mapping[str, object]) -> None:
    """仅在联网快照经完整发布校验且事务提交后调用。采集重试日志不跨会话。"""
    try:
        public = {k: v for k, v in snapshot.items() if k != "retries"}
        _write(f"{snapshot['month']}{PACKAGE_SUFFIX}", pack_snapshot(public))
    except (OSError, ValueError):
        logging.exception("公开销量已入库，未能保存桌面月榜缓存")


def restore(conn: sqlite3.Connection) -> None:
    """首次初始化临时库时重放。只读紧邻已发布数据的月份，遇到缺损立即停下。"""
    try:
        plan = _Plan.model_validate_json(read_package(_path("plan.json")))
        if plan.model_fields_set != set(_Plan.model_fields):
            raise ValueError("桌面计划记录不完整")
    except FileNotFoundError:
        plan = _Plan()
    except (OSError, ValueError):
        logging.exception("桌面更新计划不可读，暂停自动检查，可在更新中心重新保存计划")
        plan = _Plan(enabled=False)
    update_scheduler_config(conn, plan.enabled, plan.hours, plan.next_run, plan.update_mode)

    while True:
        month = next_month(conn)
        try:
            snap = unpack_snapshot(read_package(_path(month + PACKAGE_SUFFIX)))
            if snap["month"] != month:
                raise ValueError("月榜缓存与文件名不一致")
            idx = add_snapshot(conn, snap, "桌面缓存 · 公开月榜")
            if not ingest_months(conn, snapshot_id=idx):
                raise ValueError("未通过整月发布校验")
        except FileNotFoundError:
            break
        except (OSError, ValueError):
            logging.exception("未恢复 %s 桌面月榜，沿用此前连续通过核验的月份", month)
            break
