from __future__ import annotations

import re
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Dict, Optional

from fastapi import HTTPException

from ..core.database import db_conn
from ..core.config import ALLOWED_ROLES
from ..core.security import (
    create_session,
    extract_bearer_token,
    password_hash,
    revoke_session_token,
    verify_password,
)
from ..repositories.user_repository import (
    ROLE_DESCRIPTIONS,
    count_enabled_admins,
    create_first_or_default_user,
    get_user_by_id,
    get_user_by_username,
    set_user_access,
    list_all_users,
    list_audit_logs,
    record_audit_log,
)


def register_user(payload: dict) -> Dict[str, object]:
    username = str(payload.get("username", "")).strip()
    password = str(payload.get("password", ""))
    if not re.fullmatch(r"[A-Za-z0-9_]{3,24}", username):
        raise HTTPException(400, "用户名需为3-24位字母、数字或下划线")
    if len(password) < 8:
        raise HTTPException(400, "密码至少8位")
    salt = secrets.token_hex(16)
    created_at = datetime.now(timezone.utc).isoformat()
    try:
        uid, role = create_first_or_default_user(
            username=username,
            password_hash_val=password_hash(password, salt),
            salt=salt,
            created_at=created_at,
        )
    except sqlite3.IntegrityError:
        raise HTTPException(409, "用户名已存在")

    return {
        "created": True,
        "role": role,
        "user_id": uid,
        "message": "首位注册用户自动成为管理员"
        if role == "admin"
        else "注册成功，默认普通查看用户；请联系管理员分配业务角色",
    }


def login_user(payload: dict) -> Dict[str, object]:
    username = str(payload.get("username", "")).strip()
    password = str(payload.get("password", ""))
    with db_conn() as conn:
        row = get_user_by_username(conn, username)
        if not row or not verify_password(password, row["salt"], row["password_hash"]):
            raise HTTPException(401, "用户名或密码错误")
        if not row["is_active"]:
            raise HTTPException(403, "账号已被管理员停用")
        token, expires = create_session(conn, row["id"])
    return {
        "token": token,
        "expires_at": expires,
        "user": {
            "id": row["id"],
            "username": row["username"],
            "role": row["role"],
        },
    }


def logout_user(authorization: Optional[str]) -> Dict[str, object]:
    token = extract_bearer_token(authorization)
    if token:
        revoke_session_token(token)
    return {"logged_out": True}


def get_admin_users_list() -> Dict[str, object]:
    items = list_all_users()
    return {
        "items": items,
        "roles": list(ALLOWED_ROLES),
        "role_descriptions": ROLE_DESCRIPTIONS,
    }


def update_user_account(
    user_id: int, payload: dict, current_admin: dict
) -> Dict[str, object]:
    role = payload.get("role")
    active = payload.get("is_active")
    with db_conn() as conn:
        target = get_user_by_id(conn, user_id)
        if not target:
            raise HTTPException(404, "用户不存在")
        if user_id == current_admin["id"] and (
            role not in (None, "admin") or active in (False, 0)
        ):
            raise HTTPException(400, "不能降级或停用当前登录的管理员账号")
        new_role = role if role is not None else target["role"]
        if new_role not in ALLOWED_ROLES:
            raise HTTPException(400, "角色只能是 admin、analyst 或 viewer")
        new_active = (
            int(bool(active)) if active is not None else target["is_active"]
        )
        # 防止停用或降级最后一个可用管理员。
        if target["role"] == "admin" and (
            new_role != "admin" or not new_active
        ):
            admins = count_enabled_admins(conn)
            if admins <= 1:
                raise HTTPException(
                    400, "系统至少需要保留一名启用状态的管理员"
                )
        set_user_access(conn, user_id, new_role, new_active)
        record_audit_log(
            actor_id=current_admin["id"],
            actor_username=current_admin["username"],
            action="user.update",
            target_type="user",
            target_id=str(user_id),
            result="success",
            detail=f"更新用户 {target['username']}：角色={new_role}，启用状态={bool(new_active)}",
            conn=conn,
        )
    return {
        "id": user_id,
        "username": target["username"],
        "role": new_role,
        "role_description": ROLE_DESCRIPTIONS.get(new_role, ""),
        "is_active": bool(new_active),
        "status_label": "正常启用" if new_active else "已禁用",
    }


def get_audit_logs_list(limit: int = 100) -> Dict[str, object]:
    items = list_audit_logs(limit=limit)
    return {"items": items, "total": len(items)}
