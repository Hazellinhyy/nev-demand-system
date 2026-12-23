from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Header

from ...schemas.auth import LoginResponse, LogoutResponse, RegisterResponse
from ...services.auth_service import login_user, logout_user, register_user
from ..dependencies import current_user

router = APIRouter(tags=["auth"])


@router.post("/api/auth/register", response_model=RegisterResponse)
def register(payload: dict):
    return register_user(payload)


@router.post("/api/auth/login", response_model=LoginResponse)
def login(payload: dict):
    return login_user(payload)


@router.get("/api/auth/me")
def me(user=Depends(current_user)):
    return user


@router.post("/api/auth/logout", response_model=LogoutResponse)
def logout(authorization: Optional[str] = Header(default=None)):
    return logout_user(authorization)
