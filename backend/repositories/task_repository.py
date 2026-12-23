from __future__ import annotations

import sqlite3
from typing import Dict, List, Optional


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
    return [dict(r) for r in rows]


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
