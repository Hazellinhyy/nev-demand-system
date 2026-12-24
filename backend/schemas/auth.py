from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, StrictInt, model_validator

Role = Literal["admin", "analyst", "viewer"]


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str
    password: SecretStr


class CreateUser(Credentials):
    role: Role = "viewer"


class ChangePassword(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: SecretStr
    new_password: SecretStr


class UpdateUser(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role | None = None
    is_active: StrictBool | None = None
    version: StrictInt | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def check_fields(self):
        if not self.model_fields_set.intersection({"role", "is_active"}) or any(
            getattr(self, field) is None for field in self.model_fields_set
        ):
            raise ValueError("请指定有效的角色或启停状态，字段不能为空")
        return self


class SessionUser(BaseModel):
    id: int
    username: str
    role: Role
    must_change_password: bool


class UserSummary(SessionUser):
    role_description: str
    is_active: bool
    status_label: str
    created_at: str
    last_login_at: str | None
    version: int


class RegisterResponse(BaseModel):
    created: bool
    role: Role
    user_id: int
    message: str


class LoginResponse(BaseModel):
    token: str
    expires_at: str
    user: SessionUser


class LogoutResponse(BaseModel):
    logged_out: bool


class AccountCounts(BaseModel):
    total: int
    active: int
    inactive: int
    active_admins: int


class AdminUsersResponse(BaseModel):
    items: list[UserSummary]
    roles: list[Role]
    role_descriptions: dict[Role, str]
    total: int
    summary: AccountCounts
    page: int
    page_size: int


class AuditLogItem(BaseModel):
    id: int
    actor_id: int | None = None
    actor_username: str
    action: str
    target_type: str
    target_id: str
    target_username: str | None = None
    result: str
    detail: str | None = None
    created_at: str


class AuditLogsResponse(BaseModel):
    items: list[AuditLogItem]
    total: int
    matched_total: int
    page: int
    page_size: int
