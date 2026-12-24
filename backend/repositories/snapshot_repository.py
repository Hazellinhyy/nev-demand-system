from __future__ import annotations

import json
import sqlite3
from typing import Callable, Dict, List, Optional, Tuple


def get_snapshot_body(
    conn: sqlite3.Connection, idx: Optional[int]
) -> Optional[Dict[str, object]]:
    if idx is None:
        return None
    row = conn.execute(
        "SELECT body FROM ev_snapshots WHERE id=?", (idx,)
    ).fetchone()
    return json.loads(row[0]) if row else None


def get_verification_pair(
    conn: sqlite3.Connection,
) -> Tuple[Optional[Dict[str, object]], Optional[Dict[str, object]]]:
    config = conn.execute("SELECT * FROM ev_config").fetchone()
    if not config:
        return None, None
    return get_snapshot_body(conn, config["october"]), get_snapshot_body(
        conn, config["may"]
    )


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
    conn: sqlite3.Connection, stats_fn: Callable[[Dict[str, object]], Dict[str, object]]
) -> List[Dict[str, object]]:
    items: List[Dict[str, object]] = []
    complete_months: set[str] = set()
    for r in conn.execute(
        "SELECT * FROM ev_snapshots ORDER BY month DESC, id DESC"
    ):
        if r["state"] == "暂无数据" and r["month"] in complete_months:
            continue
        if r["state"] in ("暂无数据", "已入库"):
            complete_months.add(r["month"])
        info = dict(r)
        snap = json.loads(info.pop("body"))
        items.append({**info, **stats_fn(snap)})
    return items


def get_active_autohome_specs(
    conn: sqlite3.Connection,
) -> List[Dict[str, object]]:
    return [
        json.loads(r[0])
        for r in conn.execute("SELECT record FROM ah_active ORDER BY specid")
    ]


def save_snapshot(
    conn: sqlite3.Connection, snapshot: dict, state: str, origin: str, created: str
) -> int:
    month = snapshot["month"]
    body = json.dumps(snapshot, ensure_ascii=False)
    if state == "暂无数据":
        # 空榜仅更新非随包快照，任务日志仍按次记录。
        old = conn.execute(
            "SELECT id FROM ev_snapshots WHERE month=? AND state='暂无数据' AND origin!='随包实测'",
            (month,),
        ).fetchone()
        if old:
            conn.execute(
                "UPDATE ev_snapshots SET body=?,origin=?,created=? WHERE id=?",
                (body, origin, created, old[0]),
            )
            return old[0]
    cursor = conn.execute(
        "INSERT INTO ev_snapshots(month,state,origin,created,body) VALUES(?,?,?,?,?)",
        (month, state, origin, created, body),
    )
    return cursor.lastrowid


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
    return {
        row[0] for row in conn.execute("SELECT month FROM ev_snapshots WHERE state='已入库'")
    }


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


def snapshot_note(conn: sqlite3.Connection, idx: int) -> str:
    return conn.execute(
        "SELECT note FROM ev_snapshots WHERE id=?", (idx,)
    ).fetchone()[0]


def recent_by_actor(conn: sqlite3.Connection, actor: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id,month,state,origin,created,note,body FROM ev_snapshots "
        "WHERE origin=? ORDER BY id DESC LIMIT 10",
        (actor,),
    ).fetchall()


def quality_counts(conn: sqlite3.Connection) -> tuple[int, int, int, int]:
    """按同一快照统计隔离销量、最新隔离参数页、配置问题和有效配置。"""
    row = conn.execute(
        """
        SELECT (SELECT COUNT(*) FROM ev_snapshots WHERE state='异常隔离'),
               COALESCE(SUM(CASE WHEN status='异常隔离' THEN 1 ELSE 0 END), 0),
               COALESCE(SUM(issue), 0),
               (SELECT COUNT(*) FROM ah_active)
        FROM ah_pages
        WHERE id IN (SELECT MAX(id) FROM ah_pages GROUP BY sid)
        """
    ).fetchone()
    return tuple(row)
