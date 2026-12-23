from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import pandas as pd
from fastapi import Depends, File, Header, HTTPException, UploadFile

from .api.dependencies import (
    current_user,
    require_admin,
    require_analyst,
    require_roles,
)
from .api.routers import (
    experiments_router,
    forecast_router,
    health_router,
    market_router,
    reports_router,
)
from .api.routers.experiments import (
    compare_models,
    forecast_runs,
    publish_forecast_run,
    save_forecast_run,
)
from .api.routers.forecast import forecast
from .api.routers.health import health
from .api.routers.market import (
    data_quality,
    energy_distribution,
    filters,
    monthly,
    overview,
    top,
    vehicles,
    versions,
)
from .api.routers.reports import experiment_report, export_experiment
from .app import app, create_app, lifespan
from .core.config import (
    ALLOWED_ROLES,
    DATA,
    DB_FILE,
    FRONTEND,
    MAX_UPLOAD_BYTES,
    ROOT,
    SALES_FILE,
    SPECS_FILE,
    UPLOAD_DIR,
    get_sales_file,
    get_specs_file,
    get_upload_dir,
)
from .core.database import db_conn, init_db
from .core.security import (
    _password_hash,
    create_session,
    extract_bearer_token,
    password_hash,
    revoke_session_token,
    token_digest,
    verify_password,
)
from .core.version_context import ACTIVE, version_scope_middleware
from .domain.forecasting import (
    ALGORITHM_NAMES,
    _lag_matrix,
    _metrics,
    _predict_named,
    _recursive_ml,
    fit_forecast,
)
from .energy import label, series_key as clean_name
from .services.forecast_service import (
    _series_for_vehicle,
    observation_log,
    time_scope,
)
from .services.market_service import (
    APPROVED_SPEC_COUNT,
    EXTENDED,
    NEV_TYPES,
    RAW_SALES,
    SALES_COLUMNS,
    SPECS,
    SPEC_REV,
    UNRESOLVED,
    USING_TEACHER,
    annotate,
    data_label,
    filtered_sales,
    load_data,
    month_text,
    parse_price,
    query_name,
    resolve_energy,
    view,
)

scope = version_scope_middleware

init_db()

# 挂载阶段 4 拆分的市场、健康检查、预测、对比实验与报告路由
app.include_router(health_router)
app.include_router(market_router)
app.include_router(forecast_router)
app.include_router(experiments_router)
app.include_router(reports_router)


# -------------------- 认证、用户与数据集路由（阶段 5 拆分目标） --------------------
@app.post("/api/auth/register")
def register(payload: dict):
    username = str(payload.get("username", "")).strip()
    password = str(payload.get("password", ""))
    if not re.fullmatch(r"[A-Za-z0-9_]{3,24}", username):
        raise HTTPException(400, "用户名需为3-24位字母、数字或下划线")
    if len(password) < 8:
        raise HTTPException(400, "密码至少8位")
    salt = secrets.token_hex(16)
    with db_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        role = "admin" if count == 0 else "viewer"
        try:
            cur = conn.execute(
                "INSERT INTO users(username,password_hash,salt,role,created_at) VALUES(?,?,?,?,?)",
                (
                    username,
                    _password_hash(password, salt),
                    salt,
                    role,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            uid = cur.lastrowid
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


@app.post("/api/auth/login")
def login(payload: dict):
    username, password = (
        str(payload.get("username", "")).strip(),
        str(payload.get("password", "")),
    )
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username=?", (username,)
        ).fetchone()
        if not row or not hmac.compare_digest(
            row["password_hash"], _password_hash(password, row["salt"])
        ):
            raise HTTPException(401, "用户名或密码错误")
        if not row["is_active"]:
            raise HTTPException(403, "账号已被管理员停用")
        token = secrets.token_urlsafe(36)
        expires = datetime.now(timezone.utc) + timedelta(hours=12)
        conn.execute(
            "INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)",
            (
                hashlib.sha256(token.encode()).hexdigest(),
                row["id"],
                expires.isoformat(),
            ),
        )
    return {
        "token": token,
        "expires_at": expires.isoformat(),
        "user": {
            "id": row["id"],
            "username": row["username"],
            "role": row["role"],
        },
    }


@app.get("/api/auth/me")
def me(user=Depends(current_user)):
    return user


@app.get("/api/admin/users")
def admin_users(user=Depends(require_admin)):
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT id,username,role,is_active,created_at FROM users ORDER BY id"
        ).fetchall()
    return {
        "items": [dict(r) for r in rows],
        "roles": ["admin", "analyst", "viewer"],
    }


@app.patch("/api/admin/users/{user_id}")
def update_user(user_id: int, payload: dict, user=Depends(require_admin)):
    role = payload.get("role")
    active = payload.get("is_active")
    allowed = {"admin", "analyst", "viewer"}
    with db_conn() as conn:
        target = conn.execute(
            "SELECT id,username,role,is_active FROM users WHERE id=?",
            (user_id,),
        ).fetchone()
        if not target:
            raise HTTPException(404, "用户不存在")
        if user_id == user["id"] and (
            role not in (None, "admin") or active in (False, 0)
        ):
            raise HTTPException(400, "不能降级或停用当前登录的管理员账号")
        new_role = role if role is not None else target["role"]
        if new_role not in allowed:
            raise HTTPException(400, "角色只能是 admin、analyst 或 viewer")
        new_active = (
            int(bool(active)) if active is not None else target["is_active"]
        )
        # 防止停用或降级最后一个可用管理员。
        if target["role"] == "admin" and (
            new_role != "admin" or not new_active
        ):
            admins = conn.execute(
                "SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1"
            ).fetchone()[0]
            if admins <= 1:
                raise HTTPException(
                    400, "系统至少需要保留一名启用状态的管理员"
                )
        conn.execute(
            "UPDATE users SET role=?,is_active=? WHERE id=?",
            (new_role, new_active, user_id),
        )
        if not new_active:
            conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    return {"id": user_id, "role": new_role, "is_active": bool(new_active)}


@app.post("/api/auth/logout")
def logout(authorization: Optional[str] = Header(default=None)):
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        with db_conn() as conn:
            conn.execute(
                "DELETE FROM sessions WHERE token_hash=?",
                (hashlib.sha256(token.encode()).hexdigest(),),
            )
    return {"logged_out": True}


@app.get("/api/datasets")
def list_datasets(user=Depends(require_analyst)):
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT d.id,d.original_name,d.file_type,d.size_bytes,d.uploaded_at,d.row_count,d.status,d.uploaded_by,u.username FROM datasets d LEFT JOIN users u ON u.id=d.uploaded_by ORDER BY d.id DESC"
        ).fetchall()
    items = [dict(r) for r in rows]
    if user["role"] != "admin":
        items = [
            x
            for x in items
            if x["uploaded_by"] == user["id"] or x["status"] == "已审核通过"
        ]
    return {
        "items": items,
        "active_sources": [SALES_FILE.name, SPECS_FILE.name],
        "note": "上传文件先进入待审核区，不会自动覆盖当前分析数据。",
    }


@app.post("/api/datasets/upload")
async def upload_dataset(
    file: UploadFile = File(...), user=Depends(require_analyst)
):
    name = Path(file.filename or "dataset").name
    suffix = Path(name).suffix.lower()
    if suffix not in {".csv", ".xlsx"}:
        raise HTTPException(400, "仅支持 CSV 和 XLSX 文件")
    content = await file.read(50 * 1024 * 1024 + 1)
    if not content or len(content) > 50 * 1024 * 1024:
        raise HTTPException(400, "文件为空或超过50MB限制")
    stored = (
        f"{datetime.now().strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(4)}{suffix}"
    )
    upload_dir = get_upload_dir()
    upload_dir.mkdir(parents=True, exist_ok=True)
    target = upload_dir / stored
    target.write_bytes(content)
    rows, status = None, "待校验"
    try:
        if suffix == ".csv":
            try:
                frame = pd.read_csv(
                    target, nrows=100000, encoding="utf-8-sig", low_memory=False
                )
            except UnicodeDecodeError:
                frame = pd.read_csv(
                    target, nrows=100000, encoding="gb18030", low_memory=False
                )
        else:
            frame = pd.read_excel(target, nrows=100000)
        rows, status = int(len(frame)), "待审核"
    except Exception as exc:
        target.unlink(missing_ok=True)
        raise HTTPException(400, f"文件读取失败：{str(exc)[:180]}")
    with db_conn() as conn:
        cur = conn.execute(
            "INSERT INTO datasets(original_name,stored_name,file_type,size_bytes,uploaded_by,uploaded_at,row_count,status) VALUES(?,?,?,?,?,?,?,?)",
            (
                name,
                stored,
                suffix,
                len(content),
                user["id"],
                datetime.now(timezone.utc).isoformat(),
                rows,
                status,
            ),
        )
        did = cur.lastrowid
    return {"id": did, "filename": name, "rows": rows, "status": status}


@app.patch("/api/admin/datasets/{dataset_id}/review")
def review_dataset(
    dataset_id: int, payload: dict, user=Depends(require_admin)
):
    decision = payload.get("decision")
    if decision not in {"approve", "reject"}:
        raise HTTPException(400, "decision 只能是 approve 或 reject")
    status = "已审核通过" if decision == "approve" else "审核未通过"
    with db_conn() as conn:
        row = conn.execute(
            "SELECT id FROM datasets WHERE id=?", (dataset_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "数据集不存在")
        conn.execute(
            "UPDATE datasets SET status=? WHERE id=?", (status, dataset_id)
        )
    return {
        "id": dataset_id,
        "status": status,
        "note": "审核通过仅表示文件登记审核完成；当前版本仍需字段映射后才能切换为正式分析数据源。",
    }


@app.delete("/api/datasets/{dataset_id}")
def delete_dataset(dataset_id: int, user=Depends(require_admin)):
    with db_conn() as conn:
        row = conn.execute(
            "SELECT stored_name FROM datasets WHERE id=?", (dataset_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "数据集不存在")
        conn.execute("DELETE FROM datasets WHERE id=?", (dataset_id,))
    (get_upload_dir() / row["stored_name"]).unlink(missing_ok=True)
    return {"deleted": dataset_id}


# Import after core app/auth/database initialization to register update-centre routes.
from . import full_api as _full_api  # noqa: F401
from . import update_center as _update_center
