"""首页只展示最近的联网月榜检查，不把文件导入和普通页面访问计为采集。"""

from __future__ import annotations

from datetime import datetime

from ..collection.oweidata import CST
from ..core import config
from ..core.database import db_conn
from ..repositories.snapshot_repository import last_sales_check
from ..repositories.task_repository import get_scheduler_config
from .charging import charging_summary
from .market_service import get_versions
from .sales_publication import advance

_STATES = {
    "运行中": "checking",
    "已入库": "updated",
    "已是最新": "current",
    "暂无数据": "unpublished",
    "已完成": "current",
}


def get_freshness() -> dict:
    with db_conn() as conn:
        plan = get_scheduler_config(conn)
        task = last_sales_check(conn)
        month = get_versions()["extended"]
    if config.is_desktop() and task is None:
        from .desktop_updates import last_check

        task = last_check()
    due = plan["next_run"] if plan["enabled"] else None
    status = _STATES.get(task["state"], "error") if task else "idle"
    target = task["month"] if task else None
    if status == "checking" and month:
        target = advance(month)
    return {
        "enabled": bool(plan["enabled"]),
        "hours": plan["hours"],
        "mode": plan["update_mode"],
        "next_check": datetime.fromtimestamp(due, CST).isoformat(timespec="seconds")
        if due is not None
        else None,
        "sales": {
            "month": month,
            "status": status,
            "checked_at": task["finished"] if task else None,
            "target": target,
        },
        "charging": charging_summary(),
    }
