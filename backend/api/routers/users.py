from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ...schemas.auth import (
    AdminUsersResponse,
    AuditLogsResponse,
    UpdateUserResponse,
)
from ...services.auth_service import (
    get_admin_users_list,
    get_audit_logs_list,
    update_user_account,
)
from ..dependencies import require_admin

router = APIRouter(tags=["users"])


@router.get("/api/admin/users", response_model=AdminUsersResponse)
def admin_users(user=Depends(require_admin)):
    return get_admin_users_list()


@router.patch(
    "/api/admin/users/{user_id}", response_model=UpdateUserResponse
)
def update_user(user_id: int, payload: dict, user=Depends(require_admin)):
    return update_user_account(user_id, payload, user)


@router.get("/api/admin/audit-logs", response_model=AuditLogsResponse)
def admin_audit_logs(
    limit: int = Query(100, ge=1, le=500), user=Depends(require_admin)
):
    return get_audit_logs_list(limit=limit)
