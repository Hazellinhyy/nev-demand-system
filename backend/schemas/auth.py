from __future__ import annotations

from typing import Dict, List, Optional

from pydantic import BaseModel


class UserSummary(BaseModel):
    id: int
    username: str
    role: str
    role_description: Optional[str] = None
    is_active: Optional[bool] = None
    status_label: Optional[str] = None
    created_at: Optional[str] = None


class RegisterResponse(BaseModel):
    created: bool
    role: str
    user_id: int
    message: str


class LoginResponse(BaseModel):
    token: str
    expires_at: str
    user: Dict[str, object]


class LogoutResponse(BaseModel):
    logged_out: bool


class AdminUsersResponse(BaseModel):
    items: List[Dict[str, object]]
    roles: List[str]
    role_descriptions: Dict[str, str]


class UpdateUserResponse(BaseModel):
    id: int
    username: str
    role: str
    role_description: str
    is_active: bool
    status_label: str


class AuditLogItem(BaseModel):
    id: int
    actor_id: Optional[int] = None
    actor_username: str
    action: str
    target_type: str
    target_id: str
    result: str
    detail: Optional[str] = None
    created_at: str


class AuditLogsResponse(BaseModel):
    items: List[AuditLogItem]
    total: int
