from __future__ import annotations

import json
import sqlite3
from typing import Callable, Dict, List, Mapping, Optional, Tuple

from ..core.database import inserted_id


def has_upload_receipt(conn: sqlite3.Connection, month: str, detail: str) -> bool:
    return (
        conn.execute(
            """SELECT 1 FROM audit_logs WHERE action='update_center.stage_package'
           AND target_type='sales_package' AND result='staged'
           AND target_id=? AND detail=? LIMIT 1""",
            (month, detail),
        ).fetchone()
        is not None
    )


def get_snapshot_body(conn: sqlite3.Connection, idx: Optional[int]) -> Optional[Dict[str, object]]:
    if idx is None:
        return None
    row = conn.execute("SELECT body FROM ev_snapshots WHERE id=?", (idx,)).fetchone()
    return json.loads(row[0]) if row else None


def snapshot_record(conn: sqlite3.Connection, idx: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT month, state, note, body FROM ev_snapshots WHERE id=?", (idx,)
    ).fetchone()


def get_verification_pair(
    conn: sqlite3.Connection,
) -> Tuple[Optional[Dict[str, object]], Optional[Dict[str, object]]]:
    config = conn.execute("SELECT * FROM ev_config").fetchone()
    if not config:
        return None, None
    return get_snapshot_body(conn, config["october"]), get_snapshot_body(conn, config["may"])


def list_published_snapshots(
    conn: sqlite3.Connection,
) -> List[Tuple[str, Dict[str, object]]]:
    rows = conn.execute(
        "SELECT month, body FROM ev_snapshots WHERE state='已入库' ORDER BY month"
    ).fetchall()
    return [(str(r[0]), json.loads(r[1])) for r in rows]


def list_pending_snapshots(
    conn: sqlite3.Connection,
) -> List[sqlite3.Row]:
    return conn.execute(
        "SELECT id, month, body, origin FROM ev_snapshots WHERE state='待校验' ORDER BY month, id DESC"
    ).fetchall()


def list_snapshot_records(
    conn: sqlite3.Connection, stats_fn: Callable[[Dict[str, object], str], Mapping[str, object]]
) -> List[Dict[str, object]]:
    items: List[Dict[str, object]] = []
    complete_months: set[str] = set()
    for r in conn.execute("SELECT * FROM ev_snapshots ORDER BY month DESC, id DESC"):
        if r["state"] == "暂无数据" and r["month"] in complete_months:
            continue
        if r["state"] in ("暂无数据", "已入库"):
            complete_months.add(r["month"])
        info = dict(r)
        snap = json.loads(info.pop("body"))
        items.append({**info, **stats_fn(snap, info["month"])})
    return items


def get_active_autohome_specs(
    conn: sqlite3.Connection,
) -> List[Dict[str, object]]:
    return [json.loads(r[0]) for r in conn.execute("SELECT record FROM ah_active ORDER BY specid")]


def save_snapshot(
    conn: sqlite3.Connection,
    snapshot: dict,
    state: str,
    origin: str,
    created: str,
    *,
    task_id: int | None = None,
) -> int:
    # 空榜也保留各次任务的原始抓取内容。列表展示时按月折叠，不能改写旧任务证据。
    cursor = conn.execute(
        "INSERT INTO ev_snapshots(month,state,origin,created,body,task_id) VALUES(?,?,?,?,?,?)",
        (
            snapshot["month"],
            state,
            origin,
            created,
            json.dumps(snapshot, ensure_ascii=False),
            task_id,
        ),
    )
    return inserted_id(cursor)


def set_verification_pair(
    conn: sqlite3.Connection, october: int | None, may: int | None, *, imported: bool = False
) -> None:
    conn.execute(
        "UPDATE ev_config SET october=?,may=?,imported=CASE WHEN ? THEN 1 ELSE imported END",
        (october, may, imported),
    )


def normalize_legacy_states(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE ev_snapshots SET state='已入库' WHERE state='已审核'")
    conn.execute("UPDATE ev_snapshots SET state='待校验' WHERE state='待审核'")


def published_months(conn: sqlite3.Connection) -> set[str]:
    return {row[0] for row in conn.execute("SELECT month FROM ev_snapshots WHERE state='已入库'")}


def latest_sales_rows(conn: sqlite3.Connection) -> list:
    row = conn.execute(
        "SELECT body FROM ev_snapshots WHERE state IN ('已入库','已审核') "
        "ORDER BY month DESC,id DESC LIMIT 1"
    ).fetchone()
    return json.loads(row[0])["rows"] if row else []


def review_snapshot(
    conn: sqlite3.Connection, idx: int, state: str, reviewed: str, note: str
) -> None:
    conn.execute(
        "UPDATE ev_snapshots SET state=?,reviewer='系统自动校验',reviewed=?,note=? WHERE id=?",
        (state, reviewed, note, idx),
    )


def snapshots_for_task(conn: sqlite3.Connection, task_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id,month,state,origin,created,note,body,task_id FROM ev_snapshots "
        "WHERE task_id=? ORDER BY id DESC",
        (task_id,),
    ).fetchall()


def last_sales_update(conn: sqlite3.Connection) -> str | None:
    """只显示此发布视图有任务来源的入库时间，不把随包初始化当在线更新。"""
    return conn.execute(
        "SELECT MAX(reviewed) FROM ev_snapshots WHERE state='已入库' AND task_id IS NOT NULL"
    ).fetchone()[0]


def quality_counts(conn: sqlite3.Connection) -> tuple[int, int, int, int, int]:
    """按同一快照统计隔离销量、最新隔离参数页、配置问题和有效配置。"""
    row = conn.execute(
        """
        SELECT (SELECT COUNT(*) FROM ev_snapshots WHERE state='异常隔离'),
               COALESCE(SUM(CASE WHEN status='异常隔离' THEN 1 ELSE 0 END), 0),
               COALESCE(SUM(issue), 0),
               (SELECT COUNT(*) FROM ah_active),
               COALESCE((SELECT state IN ('失败','部分失败','异常隔离','中断')
                         FROM ev_runs WHERE kind IN ('next','both','offline') AND state<>'运行中'
                         ORDER BY id DESC LIMIT 1),0)
        FROM ah_pages
        WHERE id IN (
            SELECT MAX(id) FROM ah_pages
            WHERE status IN ('已入库', '部分入库', '异常隔离', '仅对照')
            GROUP BY sid
        )
        """
    ).fetchone()
    return tuple(row)


def last_market_task(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute(
        """SELECT kind,state,finished FROM ev_runs
        WHERE kind IN ('next','both','offline','specs','sweep','transfer','full')
        ORDER BY id DESC LIMIT 1"""
    ).fetchone()
    return dict(row) if row else None


def last_sales_check(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute(
        """SELECT r.state, r.finished,
        (SELECT s.month FROM ev_snapshots s WHERE s.task_id = r.id
         ORDER BY s.id DESC LIMIT 1) AS month
        FROM ev_runs r WHERE r.kind IN ('next','both') ORDER BY r.id DESC LIMIT 1"""
    ).fetchone()
    return dict(row) if row else None
