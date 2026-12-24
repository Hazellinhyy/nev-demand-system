from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException

from .database import db_conn

PBKDF2_ITERATIONS = 240000
SESSION_EXPIRE_HOURS = 12


def password_hash(password: str, salt: str) -> str:
    """计算 PBKDF2-HMAC-SHA256 密码哈希（保持 240,000 次迭代与既有用户库兼容）。"""
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    ).hex()


def verify_password(password: str, salt: str, expected_hash: str) -> bool:
    """常量时间比对密码哈希。"""
    return hmac.compare_digest(expected_hash, password_hash(password, salt))


def token_digest(token: str) -> str:
    """计算会话令牌的 SHA256 摘要。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def extract_bearer_token(authorization: Optional[str]) -> Optional[str]:
    """从 Authorization 请求头提取 Bearer Token。"""
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    token = authorization.split(" ", 1)[1].strip()
    return token or None


def create_session(
    conn: sqlite3.Connection, user_id: int, hours: int = SESSION_EXPIRE_HOURS
) -> tuple[str, str]:
    """为指定用户创建新会话并返回 (明文 token, ISO 过期时间)。"""
    token = secrets.token_urlsafe(36)
    expires = datetime.now(timezone.utc) + timedelta(hours=hours)
    expires_iso = expires.isoformat()
    conn.execute(
        "INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)",
        (token_digest(token), user_id, expires_iso),
    )
    return token, expires_iso


def revoke_session_token(token: str) -> None:
    """销毁单个 Bearer Token 会话。"""
    with db_conn() as conn:
        conn.execute(
            "DELETE FROM sessions WHERE token_hash=?",
            (token_digest(token),),
        )


def session_identity(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "role": row["role"],
        "must_change_password": bool(row["must_change_password"]),
    }


def resolve_session_user(token: str) -> dict:
    """根据 Bearer Token 查询并校验会话有效期与账号状态。"""
    th = token_digest(token)
    with db_conn() as conn:
        row = conn.execute(
            "SELECT u.id,u.username,u.role,u.is_active,u.must_change_password,s.expires_at "
            "FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?",
            (th,),
        ).fetchone()
    if not row or datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
        raise HTTPException(401, "登录已过期，请重新登录")
    if not row["is_active"]:
        raise HTTPException(403, "账号已被管理员停用")
    return session_identity(row)
