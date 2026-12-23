from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from ..core.database import db_conn

ROLE_DESCRIPTIONS: Dict[str, str] = {
    "admin": "系统管理员：可执行用户角色管理、数据集审核与删除、实验发布及数据更新中心运维",
    "analyst": "业务分析师：可执行单车型预测、多算法对比实验、实验报告导出及数据集上传",
    "viewer": "普通查看用户：可浏览公开市场概览、月度趋势、车系排行与已发布的实验成果",
}


def ensure_audit_table(conn: sqlite3.Connection) -> None:
    """确保 audit_logs 表在任何测试或运行期数据库实例中均存在。"""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_id INTEGER,
            actor_username TEXT NOT NULL,
            action TEXT NOT NULL,
            target_type TEXT NOT NULL,
            target_id TEXT NOT NULL,
            result TEXT NOT NULL,
            detail TEXT,
            created_at TEXT NOT NULL
        )
        """
    )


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
    if conn is not None:
        ensure_audit_table(conn)
        cur = conn.execute(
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
        return int(cur.lastrowid)

    with db_conn() as local_conn:
        ensure_audit_table(local_conn)
        cur = local_conn.execute(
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
        return int(cur.lastrowid)


def list_audit_logs(limit: int = 100) -> List[Dict[str, object]]:
    """按时间倒序查询系统操作审计日志。"""
    with db_conn() as conn:
        ensure_audit_table(conn)
        rows = conn.execute(
            "SELECT id,actor_id,actor_username,action,target_type,target_id,result,detail,created_at FROM audit_logs ORDER BY id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    return [dict(r) for r in rows]


def create_first_or_default_user(
    username: str, password_hash_val: str, salt: str, created_at: str
) -> Tuple[int, str]:
    """在事务中创建用户：若当前表无用户则自动授予 admin，否则默认 viewer。"""
    with db_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        role = "admin" if count == 0 else "viewer"
        cur = conn.execute(
            "INSERT INTO users(username,password_hash,salt,role,created_at) VALUES(?,?,?,?,?)",
            (username, password_hash_val, salt, role, created_at),
        )
        uid = int(cur.lastrowid)
        record_audit_log(
            actor_id=uid,
            actor_username=username,
            action="user.register",
            target_type="user",
            target_id=str(uid),
            result="success",
            detail=f"注册账号 {username}，初始角色 {role}",
            conn=conn,
        )
    return uid, role


def get_user_by_username(username: str) -> Optional[Dict[str, object]]:
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username=?", (username,)
        ).fetchone()
    return dict(row) if row else None


def get_user_by_id(user_id: int) -> Optional[Dict[str, object]]:
    with db_conn() as conn:
        row = conn.execute(
            "SELECT id,username,role,is_active,created_at FROM users WHERE id=?",
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def list_all_users() -> List[Dict[str, object]]:
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT id,username,role,is_active,created_at FROM users ORDER BY id"
        ).fetchall()
    items: List[Dict[str, object]] = []
    for r in rows:
        item = dict(r)
        is_active_bool = bool(item.get("is_active", 1))
        role = str(item.get("role", "viewer"))
        item["is_active"] = is_active_bool
        item["role_description"] = ROLE_DESCRIPTIONS.get(role, "")
        item["status_label"] = "正常启用" if is_active_bool else "已禁用"
        items.append(item)
    return items
