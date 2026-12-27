from __future__ import annotations

import sqlite3
from contextlib import nullcontext
from datetime import datetime, timezone
from typing import Optional

from ..core.database import db_conn, inserted_id

ROLE_NAMES = {"admin": "管理员", "analyst": "分析员", "viewer": "普通用户"}
ROLE_DESCRIPTIONS = {
    "admin": "管理员可管理账号、审核数据集、发布实验、核验明细和管理更新任务",
    "analyst": "分析员可查看质量明细、预测、对比模型、开展研究、管理本人实验和上传数据集",
    "viewer": "普通用户可浏览公开市场数据与质量汇总，阅读已发布的报告",
}
USER_FIELDS = "id,username,role,is_active,created_at,last_login_at,version,must_change_password"


def record_audit_log(
    actor_id: Optional[int],
    actor_username: str,
    action: str,
    target_type: str,
    target_id: str,
    result: str,
    detail: Optional[str] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> int:
    """持久化记录关键业务操作审计日志。"""
    now_iso = datetime.now(timezone.utc).isoformat()
    with nullcontext(conn) if conn is not None else db_conn() as active:
        cur = active.execute(
            """
            INSERT INTO audit_logs(actor_id,actor_username,action,target_type,target_id,result,detail,created_at)
            VALUES(?,?,?,?,?,?,?,?)
            """,
            (
                actor_id,
                actor_username,
                action,
                target_type,
                str(target_id),
                result,
                detail,
                now_iso,
            ),
        )
        return inserted_id(cur)


def list_audit_logs(
    *,
    actor: str,
    target: str,
    target_id: int | None,
    action: str,
    result: str,
    start: str | None,
    end: str | None,
    page: int,
    page_size: int,
) -> dict:
    filters = []
    values = []
    for expression, value in (
        ("instr(lower(a.actor_username),lower(?)) > 0", actor),
        ("instr(lower(u.username),lower(?)) > 0", target),
        (
            "a.target_type='user' AND a.target_id=?",
            str(target_id) if target_id is not None else None,
        ),
        ("a.action=?", action),
        ("a.result=?", result),
        ("a.created_at >= ?", start),
        ("a.created_at <= ?", end),
    ):
        if value:
            filters.append(expression)
            values.append(value)

    source = " FROM audit_logs a LEFT JOIN users u ON a.target_type='user' AND u.id=a.target_id"
    if filters:
        source += " WHERE " + " AND ".join(filters)
    with db_conn() as conn:
        conn.execute("BEGIN")
        total = conn.execute("SELECT COUNT(*)" + source, values).fetchone()[0]
        rows = conn.execute(
            "SELECT a.id,a.actor_id,a.actor_username,a.action,a.target_type,a.target_id,"
            "a.result,a.detail,a.created_at,u.username AS target_username"
            + source
            + " ORDER BY a.created_at DESC,a.id DESC LIMIT ? OFFSET ?",
            (*values, page_size, (page - 1) * page_size),
        ).fetchall()
    return {
        "items": [dict(r) for r in rows],
        "total": len(rows),
        "matched_total": total,
        "page": page,
        "page_size": page_size,
    }


def create_user(
    conn: sqlite3.Connection,
    username: str,
    password_hash: str,
    salt: str,
    role: str,
    must_change_password: bool,
) -> int:
    cur = conn.execute(
        "INSERT INTO users(username,password_hash,salt,role,created_at,must_change_password) VALUES(?,?,?,?,?,?)",
        (
            username,
            password_hash,
            salt,
            role,
            datetime.now(timezone.utc).isoformat(),
            must_change_password,
        ),
    )
    return inserted_id(cur)


def get_user_by_username(conn: sqlite3.Connection, username: str) -> sqlite3.Row | None:
    return conn.execute(
        f"SELECT {USER_FIELDS},salt,password_hash FROM users WHERE username=?", (username,)
    ).fetchone()


def get_user_by_id(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row | None:
    return conn.execute(f"SELECT {USER_FIELDS} FROM users WHERE id=?", (user_id,)).fetchone()


def count_enabled_admins(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1").fetchone()[
        0
    ]


def set_user_access(conn: sqlite3.Connection, user_id: int, role: str, active: bool) -> None:
    conn.execute(
        "UPDATE users SET role=?,is_active=?,version=version+1 WHERE id=?", (role, active, user_id)
    )
    if not active:
        conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))


def replace_password(conn: sqlite3.Connection, user_id: int, password_hash: str, salt: str) -> None:
    conn.execute(
        "UPDATE users SET password_hash=?,salt=?,must_change_password=0,version=version+1 WHERE id=?",
        (password_hash, salt, user_id),
    )
    conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))


def record_login(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute(
        "UPDATE users SET last_login_at=? WHERE id=?",
        (datetime.now(timezone.utc).isoformat(), user_id),
    )


def user_summary(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "role": row["role"],
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
        "last_login_at": row["last_login_at"],
        "version": row["version"],
        "must_change_password": bool(row["must_change_password"]),
        "role_description": ROLE_DESCRIPTIONS[row["role"]],
        "status_label": "正常启用" if row["is_active"] else "已禁用",
    }


def list_users(
    *, q: str, role: str | None, is_active: bool | None, page: int | None, page_size: int | None
) -> dict:
    filters = []
    values = []
    if q:
        filters.append("instr(lower(username),lower(?)) > 0")
        values.append(q)
    if role:
        filters.append("role=?")
        values.append(role)
    if is_active is not None:
        filters.append("is_active=?")
        values.append(is_active)
    where = " WHERE " + " AND ".join(filters) if filters else ""
    with db_conn() as conn:
        # 三次读取同一快照。无分页参数时，仍向旧客户端返回全部命中项。
        conn.execute("BEGIN")
        summary = conn.execute(
            "SELECT COUNT(*) AS total, COUNT(CASE WHEN is_active=1 THEN 1 END) AS active,"
            " COUNT(CASE WHEN is_active=0 THEN 1 END) AS inactive,"
            " COUNT(CASE WHEN role='admin' AND is_active=1 THEN 1 END) AS active_admins FROM users"
        ).fetchone()
        total = conn.execute("SELECT COUNT(*) FROM users" + where, values).fetchone()[0]
        size = page_size or (20 if page is not None else total)
        current = page or 1
        rows = conn.execute(
            f"SELECT {USER_FIELDS} FROM users" + where + " ORDER BY id LIMIT ? OFFSET ?",
            (*values, size, (current - 1) * size),
        ).fetchall()
    return {
        "items": [user_summary(r) for r in rows],
        "page": current,
        "page_size": size,
        "total": total,
        "summary": dict(summary),
    }
