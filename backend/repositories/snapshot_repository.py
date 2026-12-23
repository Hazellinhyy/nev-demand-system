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
