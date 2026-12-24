from __future__ import annotations

from fastapi import APIRouter, Depends, Header

from ...schemas.auth import (
    ChangePassword,
    Credentials,
    LoginResponse,
    LogoutResponse,
    RegisterResponse,
    SessionUser,
)
from ...services.auth_service import change_password, login_user, logout_user, register_user
from ..dependencies import session_user

router = APIRouter(tags=["auth"])


@router.post("/api/auth/register", response_model=RegisterResponse)
def register(payload: Credentials):
    return register_user(payload)


@router.post("/api/auth/login", response_model=LoginResponse)
def login(payload: Credentials):
    return login_user(payload)


@router.get("/api/auth/me", response_model=SessionUser)
def me(user=Depends(session_user)):
    return user


@router.post("/api/auth/change-password", response_model=LogoutResponse)
def change_own_password(payload: ChangePassword, user=Depends(session_user)):
    return change_password(payload, user)


@router.post("/api/auth/logout", response_model=LogoutResponse)
def logout(authorization: str | None = Header(default=None)):
    return logout_user(authorization)
