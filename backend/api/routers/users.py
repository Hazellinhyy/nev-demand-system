from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from ...schemas.auth import (
    AdminUsersResponse,
    AuditLogsResponse,
    CreateUser,
    Role,
    UpdateUser,
    UserSummary,
)
from ...services.auth_service import (
    create_managed_user,
    get_admin_users_list,
    get_audit_logs_list,
    update_user_account,
)
from ..dependencies import require_admin

router = APIRouter(tags=["users"])
Page = Annotated[int | None, Query(ge=1, le=1_000_000)]
PageSize = Annotated[int | None, Query(ge=1, le=100)]


@router.get("/api/admin/users", response_model=AdminUsersResponse)
def admin_users(
    q: str = "",
    role: Role | None = None,
    is_active: bool | None = None,
    page: Page = None,
    page_size: PageSize = None,
    user=Depends(require_admin),
):
    return get_admin_users_list(
        q=q.strip(), role=role, is_active=is_active, page=page, page_size=page_size
    )


@router.post("/api/admin/users", response_model=UserSummary)
def create_user(payload: CreateUser, user=Depends(require_admin)):
    return create_managed_user(payload, user)


@router.patch("/api/admin/users/{user_id}", response_model=UserSummary)
def update_user(
    user_id: Annotated[int, Path(le=2**63 - 1, ge=1)],
    payload: UpdateUser,
    user=Depends(require_admin),
):
    return update_user_account(user_id, payload, user)


@router.get("/api/admin/audit-logs", response_model=AuditLogsResponse)
def admin_audit_logs(
    limit: int = Query(100, ge=1, le=500),
    actor: str = "",
    target: str = "",
    target_id: int | None = Query(None, ge=1),
    action: str = "",
    result: str = "",
    start: datetime | None = None,
    end: datetime | None = None,
    page: Page = None,
    page_size: PageSize = None,
    user=Depends(require_admin),
):
    return get_audit_logs_list(
        limit=limit,
        actor=actor.strip(),
        target=target.strip(),
        target_id=target_id,
        action=action.strip(),
        result=result.strip(),
        start=start,
        end=end,
        page=page,
        page_size=page_size,
    )
