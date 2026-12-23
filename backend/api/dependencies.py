from __future__ import annotations

from typing import Optional

from fastapi import Depends, Header, HTTPException

from ..core.security import extract_bearer_token, resolve_session_user


def current_user(authorization: Optional[str] = Header(default=None)) -> dict:
    """校验当前请求携带的 Bearer Token 并返回用户字典。"""
    token = extract_bearer_token(authorization)
    if not token:
        raise HTTPException(401, "请先登录")
    return resolve_session_user(token)


def require_roles(*roles: str):
    """生成限定角色集合的 FastAPI 路由依赖。"""

    def checker(user: dict = Depends(current_user)) -> dict:
        if user["role"] not in roles:
            raise HTTPException(403, "当前角色没有执行该操作的权限")
        return user

    return checker


require_admin = require_roles("admin")
require_analyst = require_roles("admin", "analyst")
