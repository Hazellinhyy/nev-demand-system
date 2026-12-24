from __future__ import annotations

import sqlite3
from typing import Dict, List, Optional

TASK_KIND_META: Dict[str, Dict[str, str]] = {
    "research": {
        "label": "教师档案与补证批次核验",
        "source": "本地教师原件与已核对公开数据包",
        "impact_scope": "仅研究档案，不更新市场版本",
    },
    "research_fetch": {
        "label": "行业月报补采",
        "source": "指定来源的公开月报",
        "impact_scope": "新建独立研究批次，保留先前版本",
    },
    "both": {
        "label": "双表联合检查与增量更新",
        "source": "鸥维数据销量榜 + 汽车之家配置页",
        "impact_scope": "ev_snapshots + ah_pages + ah_active + EXTENDED 内存视图",
    },
    "next": {
        "label": "最新销量月份检查与入库",
        "source": "鸥维数据乘用车月销量排行榜",
        "impact_scope": "ev_snapshots + EXTENDED 内存视图",
    },
    "verify": {
        "label": "2026-10 / 2026-05 双月基准重验",
        "source": "鸥维数据乘用车月销量排行榜",
        "impact_scope": "ev_config 对照快照 + 双月门禁状态",
    },
    "specs": {
        "label": "指定/热销车系在售参数采集",
        "source": "汽车之家公开参数配置页",
        "impact_scope": "ah_pages + ah_active + EXTENDED 能源标注",
    },
    "catalog": {
        "label": "汽车之家 A-Z 车系目录同步",
        "source": "汽车之家公开车系目录",
        "impact_scope": "ah_catalog + ah_meta",
    },
    "sweep": {
        "label": "在售候选车系全目录轮换补采",
        "source": "汽车之家公开参数配置页",
        "impact_scope": "ah_pages + ah_active + EXTENDED 能源标注",
    },
    "full": {
        "label": "全目录与停售历史年款采集核验",
        "source": "汽车之家品牌/在售/停售/配置页",
        "impact_scope": "data/updates/full/v* + 历史核验报告 + 参数中心投递",
    },
    "transfer": {
        "label": "全目录在售配置向参数中心投递",
        "source": "本地已核验全目录版本包",
        "impact_scope": "ah_pages + ah_active + EXTENDED 能源标注",
    },
}


def ensure_task_columns(conn: sqlite3.Connection) -> None:
    """幂等确保 ev_runs 表包含 progress_step、result_summary、error_detail 字段。"""
    cols = {
        str(r[1]) for r in conn.execute("PRAGMA table_info(ev_runs)").fetchall()
    }
    if not cols:
        return
    if "progress_step" not in cols:
        conn.execute("ALTER TABLE ev_runs ADD COLUMN progress_step TEXT")
    if "result_summary" not in cols:
        conn.execute("ALTER TABLE ev_runs ADD COLUMN result_summary TEXT")
    if "error_detail" not in cols:
        conn.execute("ALTER TABLE ev_runs ADD COLUMN error_detail TEXT")


def enrich_task_row(row_dict: Dict[str, object]) -> Dict[str, object]:
    """补充任务类型中文名称、来源站点、影响范围、重试/续跑能力说明，绝不伪造百分比。"""
    kind = str(row_dict.get("kind") or "next")
    meta = TASK_KIND_META.get(
        kind,
        {
            "label": f"采集任务 ({kind})",
            "source": "公开网页数据源",
            "impact_scope": "增量快照与核验表",
        },
    )
    state = str(row_dict.get("state") or "")
    msg = str(row_dict.get("message") or "")
    progress_step = str(row_dict.get("progress_step") or msg or "-")
    result_summary = str(
        row_dict.get("result_summary")
        or (msg if state != "运行中" else "任务正在运行中")
    )
    error_detail = row_dict.get("error_detail") or (
        msg if ("失败" in state or state in ("异常隔离", "中断")) else None
    )
    can_retry = state in ("失败", "部分失败", "异常隔离", "中断", "已停止")
    can_resume = kind in ("full", "sweep") and state in (
        "已停止",
        "中断",
        "部分失败",
        "失败",
    )
    return {
        **row_dict,
        "kind": kind,
        "label": meta["label"],
        "source": meta["source"],
        "impact_scope": meta["impact_scope"],
        "created_at": row_dict.get("started"),
        "progress_step": progress_step,
        "result_summary": result_summary,
        "error_detail": error_detail,
        "can_retry": can_retry,
        "can_resume": can_resume,
    }


def create_task_run(
    conn: sqlite3.Connection,
    kind: str,
    actor: str,
    started: str,
    state: str = "运行中",
    message: str = "启动浏览器",
) -> int:
    ensure_task_columns(conn)
    cur = conn.execute(
        """
        INSERT INTO ev_runs(kind, actor, started, state, message, progress_step)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (kind, actor, started, state, message, message),
    )
    return int(cur.lastrowid)


def update_task_progress(
    conn: sqlite3.Connection,
    run_id: int,
    message: str,
    progress_step: Optional[str] = None,
) -> None:
    ensure_task_columns(conn)
    step = progress_step if progress_step is not None else message
    conn.execute(
        "UPDATE ev_runs SET message=?, progress_step=? WHERE id=?",
        (message, step, run_id),
    )


def finish_task_run(
    conn: sqlite3.Connection,
    run_id: int,
    state: str,
    message: str,
    finished: str,
    result_summary: Optional[str] = None,
    error_detail: Optional[str] = None,
) -> None:
    ensure_task_columns(conn)
    summary_text = result_summary if result_summary is not None else message
    conn.execute(
        """
        UPDATE ev_runs
        SET state=?, message=?, finished=?, result_summary=?, error_detail=?
        WHERE id=?
        """,
        (state, message, finished, summary_text, error_detail, run_id),
    )


def list_recent_task_runs(
    conn: sqlite3.Connection, limit: int = 30
) -> List[Dict[str, object]]:
    ensure_task_columns(conn)
    rows = conn.execute(
        "SELECT * FROM ev_runs ORDER BY id DESC LIMIT ?", (int(limit),)
    ).fetchall()
    return [enrich_task_row(dict(r)) for r in rows]


def get_task_run_by_id(
    conn: sqlite3.Connection, run_id: int
) -> Optional[Dict[str, object]]:
    ensure_task_columns(conn)
    row = conn.execute(
        "SELECT * FROM ev_runs WHERE id=?", (int(run_id),)
    ).fetchone()
    return enrich_task_row(dict(row)) if row else None


def get_recent_task_errors(
    conn: sqlite3.Connection, limit: int = 10
) -> List[Dict[str, object]]:
    ensure_task_columns(conn)
    rows = conn.execute(
        """
        SELECT * FROM ev_runs
        WHERE state IN ('失败', '部分失败', '异常隔离', '中断')
           OR error_detail IS NOT NULL
        ORDER BY id DESC LIMIT ?
        """,
        (int(limit),),
    ).fetchall()
    return [enrich_task_row(dict(r)) for r in rows]


def get_scheduler_config(conn: sqlite3.Connection) -> Dict[str, object]:
    row = conn.execute("SELECT * FROM ev_config").fetchone()
    return dict(row) if row else {}


def update_scheduler_config(
    conn: sqlite3.Connection, enabled: bool, hours: int, next_run: float
) -> None:
    conn.execute(
        "UPDATE ev_config SET enabled=?, hours=?, next_run=?",
        (enabled, hours, next_run),
    )
