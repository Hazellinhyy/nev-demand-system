from __future__ import annotations

import json
import re
import sqlite3
from typing import Dict, List, Optional, TypedDict

from ..core.database import inserted_id
from ..schemas.tasks import TaskRunItem, task_parameters

TASK_KIND_META: Dict[str, Dict[str, str]] = {
    "research": {
        "label": "研究档案与补充资料核验",
        "source": "原始研究档案和已核验的公开资料",
        "impact_scope": "仅研究档案，不更新市场版本",
    },
    "research_fetch": {
        "label": "行业月报补采",
        "source": "指定来源的公开月报",
        "impact_scope": "新建独立研究批次，保留先前版本",
    },
    "offline": {
        "label": "本机离线销量更新",
        "source": "本机收件目录与已配置的外部月包目录",
        "impact_scope": "仅更新销量快照和最新发布版本",
    },
    "both": {
        "label": "销量与车型配置更新",
        "source": "鸥维数据销量榜 + 汽车之家配置页",
        "impact_scope": "销量快照、配置页、有效配置和最新发布版本",
    },
    "next": {
        "label": "最新销量月份检查与入库",
        "source": "鸥维数据乘用车月销量排行榜",
        "impact_scope": "销量快照和最新发布版本",
    },
    "verify": {
        "label": "对照月份销量来源核验",
        "source": "鸥维数据乘用车月销量排行榜",
        "impact_scope": "对照快照和销量更新条件",
    },
    "specs": {
        "label": "指定/热销车系在售参数采集",
        "source": "汽车之家公开参数配置页",
        "impact_scope": "配置页、有效配置和最新发布版本的能源分类",
    },
    "catalog": {
        "label": "汽车之家 A-Z 车系目录同步",
        "source": "汽车之家公开车系目录",
        "impact_scope": "车系目录与同步记录",
    },
    "sweep": {
        "label": "在售候选车系全目录轮换补采",
        "source": "汽车之家公开参数配置页",
        "impact_scope": "配置页、有效配置和最新发布版本的能源分类",
    },
    "full": {
        "label": "全目录与停售历史年款采集核验",
        "source": "汽车之家品牌/在售/停售/配置页",
        "impact_scope": "历史配置、核验报告和配置入库审核",
    },
    "transfer": {
        "label": "在售配置入库审核",
        "source": "本地已核验全目录版本包",
        "impact_scope": "配置页、有效配置和最新发布版本的能源分类",
    },
}


def _read_parameters(raw: object, kind: str) -> dict | None:
    if not isinstance(raw, str):
        return None
    try:
        params = json.loads(raw)
        if not isinstance(params, dict) or params.get("kind") != kind:
            return None
        if kind in ("research", "research_fetch"):
            # 补采来源和基准批次按任务编号单独保存在 research_sources。
            return {"kind": kind}
        return task_parameters(**params)
    except (ValueError, TypeError):
        return None


def _task_json(raw: object):
    if not isinstance(raw, str):
        raise ValueError("任务记录不是 JSON 文本")
    return json.loads(raw)


def enrich_task_row(row_dict: Dict[str, object]) -> Dict[str, object]:
    """补充任务类型中文名称、来源站点、影响范围、重试/续跑能力说明，绝不伪造百分比。"""
    kind = str(row_dict.get("kind") or "")
    raw = row_dict.pop("params_json", None)
    params = _read_parameters(raw, kind)
    replayable = params is not None or kind == "research"
    has_source = row_dict.pop("has_source", False)
    if kind == "research_fetch":
        replayable = bool(has_source)
    targets_json = row_dict.pop("targets_json", None)
    completed_json = row_dict.pop("completed_json", None)
    context_json = row_dict.pop("context_json", None)
    try:
        targets = _task_json(targets_json) if targets_json is not None else None
        completed = _task_json(completed_json) if completed_json is not None else []
        context = _task_json(context_json) if context_json is not None else {}
        if not isinstance(context, dict) or not isinstance(completed, list):
            raise ValueError
        if kind in ("next", "both", "offline") and not re.fullmatch(
            r"[0-9]{4}-(0[1-9]|1[0-2])", context.get("sales_cutoff", "")
        ):
            replayable = False
        if kind == "transfer" and not context.get("release"):
            replayable = False
        if kind == "full" and type(context.get("workspace")) is not int:
            replayable = False
        if targets is not None:
            if (
                completed_json is None
                or not isinstance(targets, list)
                or not all(
                    isinstance(sid, str) and re.fullmatch("[1-9][0-9]{0,6}", sid) for sid in targets
                )
            ):
                raise ValueError
            if (
                not set(completed).issubset(targets)
                or len(set(targets)) != len(targets)
                or len(set(completed)) != len(completed)
            ):
                raise ValueError
            if params and params.get("sid") and targets != [params["sid"]]:
                raise ValueError
        elif kind in ("specs", "both", "sweep") or completed:
            replayable = False
    except (ValueError, TypeError):
        targets, completed, context = None, [], {}
        replayable = False
    if not replayable:
        params = None
    meta = TASK_KIND_META.get(
        kind,
        {
            "label": "数据采集",
            "source": "公开网页数据源",
            "impact_scope": "增量快照与核验表",
        },
    )
    state = str(row_dict.get("state") or "")
    msg = str(row_dict.get("message") or "")
    progress_step = str(row_dict.get("progress_step") or msg or "-")
    result_summary = str(
        row_dict.get("result_summary") or (msg if state != "运行中" else "任务正在运行中")
    )
    error_detail = row_dict.get("error_detail") or (
        msg if ("失败" in state or state in ("异常隔离", "中断")) else None
    )
    can_retry = replayable and state in ("失败", "部分失败", "异常隔离", "中断", "已停止")
    can_resume = (
        replayable
        and kind in ("full", "sweep")
        and state
        in (
            "已停止",
            "中断",
            "部分失败",
            "失败",
        )
    )
    return {
        **row_dict,
        "kind": kind,
        "params": params,
        "targets": targets,
        "completed": completed,
        "context": context,
        "snapshot_link_status": "legacy_unknown" if raw is None else "recorded",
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
    *,
    sid: str | None = None,
    limit: int = 8,
    parent_task_id: int | None = None,
    scheduled: bool = False,
    targets: list[str] | None = None,
    completed: list[str] | None = None,
    context: dict | None = None,
) -> int:
    params = (
        {"kind": kind}
        if kind in ("research", "research_fetch")
        else task_parameters(kind, sid, limit)
    )
    trigger = "retry" if parent_task_id is not None else "scheduled" if scheduled else "manual"
    cur = conn.execute(
        """
        INSERT INTO ev_runs(kind,actor,started,state,message,progress_step,params_json,
                            parent_task_id,trigger_source,targets_json,completed_json,context_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            kind,
            actor,
            started,
            state,
            message,
            message,
            json.dumps(params),
            parent_task_id,
            trigger,
            json.dumps(targets) if targets is not None else None,
            json.dumps(completed or []),
            json.dumps(context or {}),
        ),
    )
    return inserted_id(cur)


def save_completed(conn: sqlite3.Connection, run_id: int, completed: list[str]) -> None:
    conn.execute(
        "UPDATE ev_runs SET completed_json=? WHERE id=?",
        (json.dumps(completed), run_id),
    )


def save_context(conn: sqlite3.Connection, run_id: int, context: dict) -> None:
    conn.execute(
        "UPDATE ev_runs SET context_json=? WHERE id=?",
        (json.dumps(context), run_id),
    )


def count_retries(conn: sqlite3.Connection, run_id: int) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM ev_runs WHERE parent_task_id=?", (run_id,)
    ).fetchone()[0]


def update_task_progress(
    conn: sqlite3.Connection,
    run_id: int,
    message: str,
    progress_step: Optional[str] = None,
) -> None:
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
    summary_text = result_summary if result_summary is not None else message
    conn.execute(
        """
        UPDATE ev_runs
        SET state=?, message=?, finished=?, result_summary=?, error_detail=?
        WHERE id=?
        """,
        (state, message, finished, summary_text, error_detail, run_id),
    )


_RUN_SELECT = """SELECT r.*, CASE WHEN kind='research_fetch'
  THEN EXISTS(SELECT 1 FROM research_sources WHERE task_id=r.id) END AS has_source
  FROM ev_runs r"""


def list_recent_task_runs(conn: sqlite3.Connection, limit: int = 30) -> List[Dict[str, object]]:
    rows = conn.execute(_RUN_SELECT + " ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    return [enrich_task_row(dict(r)) for r in rows]


def get_task_run_by_id(conn: sqlite3.Connection, run_id: int) -> Optional[Dict[str, object]]:
    row = conn.execute(_RUN_SELECT + " WHERE id=?", (int(run_id),)).fetchone()
    return enrich_task_row(dict(row)) if row else None


def require_task_run(conn: sqlite3.Connection, run_id: int) -> TaskRunItem:
    """执行前使用与任务详情相同的字段约束，缺失任务不得按默认计划采集。"""
    row = get_task_run_by_id(conn, run_id)
    if row is None:
        raise LookupError("任务记录不存在")
    return TaskRunItem.model_validate(row)


def pending_full_tasks(conn: sqlite3.Connection):
    """只列出尚未被后续重试接替的全目录任务。"""
    rows = conn.execute(
        _RUN_SELECT
        + """
        WHERE r.kind='full' AND NOT EXISTS(
            SELECT 1 FROM ev_runs child WHERE child.parent_task_id=r.id
        ) ORDER BY r.id DESC"""
    )
    for row in rows:
        task = enrich_task_row(dict(row))
        if task["can_resume"]:
            yield task


def get_recent_task_errors(conn: sqlite3.Connection, limit: int = 10) -> List[Dict[str, object]]:
    rows = conn.execute(
        _RUN_SELECT
        + """
        WHERE state IN ('失败', '部分失败', '异常隔离', '中断')
           OR error_detail IS NOT NULL
        ORDER BY id DESC LIMIT ?
        """,
        (int(limit),),
    ).fetchall()
    return [enrich_task_row(dict(r)) for r in rows]


class SchedulerConfig(TypedDict):
    id: int
    enabled: int
    hours: int
    next_run: float | None
    october: int | None
    may: int | None
    imported: int
    schedule_version: int
    update_mode: str


def get_scheduler_config(conn: sqlite3.Connection) -> SchedulerConfig:
    row = conn.execute("SELECT * FROM ev_config WHERE id=1").fetchone()
    if row is None:
        raise RuntimeError("缺少数据更新计划配置")
    return SchedulerConfig(
        id=row["id"],
        enabled=row["enabled"],
        hours=row["hours"],
        next_run=row["next_run"],
        october=row["october"],
        may=row["may"],
        imported=row["imported"],
        schedule_version=row["schedule_version"],
        update_mode=row["update_mode"],
    )


def update_scheduler_config(
    conn: sqlite3.Connection,
    enabled: bool,
    hours: int,
    next_run: float,
    update_mode: str | None = None,
) -> None:
    conn.execute(
        "UPDATE ev_config SET enabled=?, hours=?, next_run=?, "
        "update_mode=COALESCE(?,update_mode), schedule_version=schedule_version+1",
        (enabled, hours, next_run, update_mode),
    )


def interrupt_unfinished_runs(conn: sqlite3.Connection, finished: str) -> None:
    conn.execute(
        "UPDATE ev_runs SET state='中断',message='上次运行未完成',finished=?,"
        "result_summary='上次运行未完成' WHERE state='运行中'",
        (finished,),
    )


def running_sweep_id(conn: sqlite3.Connection) -> int | None:
    row = conn.execute(
        "SELECT id FROM ev_runs WHERE state='运行中' AND kind IN ('sweep','full')"
        " ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return int(row[0]) if row else None


def schedule_due(conn: sqlite3.Connection, expected: dict, now: float) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM ev_config WHERE id=1 AND enabled "
            "AND (next_run<=? OR (? AND update_mode IN ('offline','auto'))) "
            "AND schedule_version=? AND next_run=? AND hours=?",
            (
                now,
                bool(expected.get("inbox_changed")),
                expected["schedule_version"],
                expected["next_run"],
                expected["hours"],
            ),
        ).fetchone()
        is not None
    )


def advance_started_schedule(conn: sqlite3.Connection, expected: dict, started: float) -> None:
    """调用方在同一短事务内核验计划、登记任务、启动线程并确认本周期。"""
    cursor = conn.execute(
        "UPDATE ev_config SET next_run=? + hours * 3600 "
        "WHERE id=1 AND enabled AND schedule_version=? AND next_run=? AND hours=?",
        (started, expected["schedule_version"], expected["next_run"], expected["hours"]),
    )
    if cursor.rowcount != 1:
        raise RuntimeError("计划已变更，取消本次启动")
