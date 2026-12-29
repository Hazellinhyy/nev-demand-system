from __future__ import annotations

import re
import secrets
import sqlite3
from datetime import datetime, timezone

from fastapi import HTTPException

from ..core import config
from ..core.config import ALLOWED_ROLES
from ..core.database import db_conn
from ..core.security import (
    create_session,
    extract_bearer_token,
    password_hash,
    recheck_session,
    revoke_session_token,
    session_identity,
    verify_password,
)
from ..repositories import user_repository as users
from ..schemas.auth import ChangePassword, CreateUser, Credentials, UpdateUser


def _new_password(password: str) -> tuple[str, str]:
    if len(password) < 8:
        raise HTTPException(400, "密码至少8位")
    salt = secrets.token_hex(16)
    return password_hash(password, salt), salt


def check_write_access(
    conn: sqlite3.Connection, actor: dict, *, roles: tuple[str, ...] = ("admin",)
) -> sqlite3.Row:
    # 授权与写入之间可能有其他管理员调整账号，以取得写锁后的实际状态为准。
    row = users.get_user_by_id(conn, actor["id"])
    if (
        not row
        or not row["is_active"]
        or row["must_change_password"]
        or row["role"] not in roles
        or row["role"] != actor.get("role")
    ):
        raise HTTPException(403, "账号权限已变更，请刷新页面后重新操作")
    recheck_session(conn, actor, row)
    return row


def _audit_user(
    conn: sqlite3.Connection, actor: sqlite3.Row | None, uid: int, action: str, detail: str
):
    users.record_audit_log(
        actor_id=actor["id"] if actor else None,
        actor_username=actor["username"] if actor else "本机部署者",
        action=action,
        target_type="user",
        target_id=str(uid),
        result="success",
        detail=detail,
        conn=conn,
    )


def _written_user(conn: sqlite3.Connection, uid: int) -> sqlite3.Row:
    row = users.get_user_by_id(conn, uid)
    if row is None:
        raise sqlite3.IntegrityError("用户变更后无法读取账号")
    return row


def _create_account(
    username: str, password: str, role: str, *, admin: dict | None = None, initialize: bool = False
) -> dict:
    username = username.strip()
    if not re.fullmatch(r"[A-Za-z0-9_]{3,24}", username):
        raise HTTPException(400, "用户名需为3-24位字母、数字或下划线")
    digest, salt = _new_password(password)
    with db_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if initialize and users.count_enabled_admins(conn):
            raise HTTPException(409, "已有启用管理员，无需再次初始化")
        actor = check_write_access(conn, admin) if admin else None
        if users.get_user_by_username(conn, username):
            raise HTTPException(409, "用户名已存在")
        uid = users.create_user(
            conn, username, digest, salt, role, must_change_password=admin is not None
        )
        target = _written_user(conn, uid)
        if initialize:
            action = "user.init_admin"
        elif admin:
            action = "user.create"
        else:
            action = "user.register"
            actor = target
        _audit_user(
            conn, actor, uid, action, f"新账号 {username}，初始角色为{users.ROLE_NAMES[role]}"
        )
    return users.user_summary(target)


def initialize_admin(username: str, password: str) -> dict:
    """仅供服务停机时的本机运维入口调用。"""
    return _create_account(username, password, "admin", initialize=True)


def initialize_showcase() -> None:
    """只为显式启动的临时答辩库创建三个账号。认证与会话仍走普通登录流程。"""
    if config.PROFILE != "showcase":
        raise ValueError("公开演示账号仅限临时答辩环境")
    with db_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            raise ValueError("已有用户，拒绝写入公开演示账号")
        for role in ALLOWED_ROLES:
            username = f"demo_{role}"
            digest, salt = _new_password(f"NEV@{role.capitalize()}26")
            uid = users.create_user(conn, username, digest, salt, role, must_change_password=False)
            _audit_user(
                conn,
                None,
                uid,
                "user.create",
                f"临时答辩账号 {username}，角色为{users.ROLE_NAMES[role]}",
            )
    config.SHOWCASE_DB = config.get_db_file()


def register_user(payload: Credentials) -> dict:
    account = _create_account(payload.username, payload.password.get_secret_value(), "viewer")
    return {
        "created": True,
        "role": account["role"],
        "user_id": account["id"],
        "message": "注册成功，当前角色为普通用户。请联系管理员分配业务角色。",
    }


def create_managed_user(payload: CreateUser, current_admin: dict) -> dict:
    return _create_account(
        payload.username, payload.password.get_secret_value(), payload.role, admin=current_admin
    )


def login_user(payload: Credentials) -> dict:
    username = payload.username.strip()
    password = payload.password.get_secret_value()
    with db_conn() as conn:
        account = users.get_user_by_username(conn, username)
        if not account or not verify_password(password, account["salt"], account["password_hash"]):
            raise HTTPException(401, "用户名或密码错误")
        # 不在密码计算期间阻塞其他账号写入。重新检查，防止签发已改密账号的旧会话。
        conn.execute("BEGIN IMMEDIATE")
        row = users.get_user_by_username(conn, username)
        if not row or row["password_hash"] != account["password_hash"]:
            raise HTTPException(401, "账号信息已变更，请重新登录")
        if not row["is_active"]:
            raise HTTPException(403, "账号已被管理员停用")
        token, expires = create_session(conn, row["id"])
        users.record_login(conn, row["id"])
    return {"token": token, "expires_at": expires, "user": session_identity(row)}


def change_password(payload: ChangePassword, current: dict) -> dict:
    old = payload.current_password.get_secret_value()
    new = payload.new_password.get_secret_value()
    with db_conn() as conn:
        row = users.get_user_by_username(conn, current["username"])
        if not row or row["id"] != current["id"] or not row["is_active"]:
            raise HTTPException(401, "账号状态已变更，请重新登录")
        if not verify_password(old, row["salt"], row["password_hash"]):
            raise HTTPException(400, "当前密码不正确")
        if old == new:
            raise HTTPException(400, "新密码须与当前密码不同")
        digest, salt = _new_password(new)
        conn.execute("BEGIN IMMEDIATE")
        latest = users.get_user_by_username(conn, current["username"])
        if not latest or not latest["is_active"] or latest["password_hash"] != row["password_hash"]:
            raise HTTPException(401, "账号状态已变更，请重新登录")
        recheck_session(conn, current, latest)
        users.replace_password(conn, row["id"], digest, salt)
        _audit_user(conn, row, row["id"], "user.change_password", "本人修改密码，原有会话已失效")
    return {"logged_out": True}


def logout_user(authorization: str | None) -> dict:
    token = extract_bearer_token(authorization)
    if token:
        revoke_session_token(token)
    return {"logged_out": True}


def get_admin_users_list(**filters) -> dict:
    return {
        **users.list_users(**filters),
        "roles": list(ALLOWED_ROLES),
        "role_descriptions": users.ROLE_DESCRIPTIONS,
    }


def update_user_account(user_id: int, payload: UpdateUser, current_admin: dict) -> dict:
    with db_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        actor = check_write_access(conn, current_admin)
        target = users.get_user_by_id(conn, user_id)
        if not target:
            raise HTTPException(404, "用户不存在")
        old_role = target["role"]
        old_active = bool(target["is_active"])
        new_role = payload.role or old_role
        new_active = old_active if payload.is_active is None else payload.is_active
        if (new_role, new_active) == (old_role, old_active):
            return users.user_summary(target)
        if payload.version is not None and target["version"] != payload.version:
            raise HTTPException(409, "账号已被修改，请刷新后重新确认")
        if user_id == actor["id"] and (new_role != "admin" or not new_active):
            raise HTTPException(400, "不能降级或停用当前登录的管理员账号")
        if old_active and old_role == "admin" and (new_role != "admin" or not new_active):
            if users.count_enabled_admins(conn) <= 1:
                raise HTTPException(400, "系统至少需要保留一名启用状态的管理员")
        users.set_user_access(conn, user_id, new_role, new_active)
        if old_role != new_role:
            _audit_user(
                conn,
                actor,
                user_id,
                "user.role",
                f"角色由{users.ROLE_NAMES[old_role]}改为{users.ROLE_NAMES[new_role]}",
            )
        if old_active != new_active:
            _audit_user(
                conn,
                actor,
                user_id,
                "user.enable" if new_active else "user.disable",
                "已停用 → 启用，需重新登录" if new_active else "已启用 → 停用，原有会话已失效",
            )
        return users.user_summary(_written_user(conn, user_id))


def _utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def get_audit_logs_list(
    *,
    limit: int,
    page: int | None,
    page_size: int | None,
    start: datetime | None,
    end: datetime | None,
    **filters,
) -> dict:
    begin, finish = _utc(start), _utc(end)
    if begin and finish and begin > finish:
        raise HTTPException(400, "开始时间不能晚于结束时间")
    return users.list_audit_logs(
        **filters,
        start=begin,
        end=finish,
        page=page or 1,
        page_size=page_size or (20 if page is not None else limit),
    )
