from __future__ import annotations

import os

os.environ.setdefault("OMP_NUM_THREADS", "1")
import math
import re
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "raw"
SALES_FILE = Path(os.getenv("SALES_FILE", DATA / "monthly_vehicle_sales.xlsx"))
SPECS_FILE = Path(os.getenv("SPECS_FILE", DATA / "autohome_vehicle_specs.csv"))


@asynccontextmanager
async def lifespan(app):
    _update_center.start_scheduler()
    try:
        yield
    finally:
        _update_center.stop_scheduler()


app = FastAPI(
    lifespan=lifespan,
    title="新能源汽车市场需求预测系统",
    version="6.0.0",
    description="基于月度车系销量与汽车之家配置数据",
)


from .energy import label, series_key as clean_name
from .may_reconcile import OLD_NAMES
from .history_clean import baseline
from .audit import filehash, BASEHASH

USING_TEACHER = SALES_FILE.exists() and filehash(SALES_FILE) == BASEHASH


def query_name(name):
    # 10 月“魏牌 高山”与“魏牌 高山新能源”同时存在。新月份有精确同名行时优先使用原名。
    if USING_TEACHER and name in OLD_NAMES and not view().vehicle.eq(name).any():
        return OLD_NAMES[name]
    return name


def parse_price(value: object) -> Optional[float]:
    if pd.isna(value):
        return None
    m = re.search(r"\d+(?:\.\d+)?", str(value).replace(",", ""))
    return float(m.group()) if m else None


NEV_TYPES = {"纯电动", "插电式混合动力", "增程式", "氢燃料", "新能源（多种动力）"}
UNRESOLVED = {"未匹配", "多种能源/待核验", "未注明"}
SALES_COLUMNS = [
    "month",
    "rank",
    "vehicle",
    "sales",
    "maker",
    "price_range",
    "vehicle_id",
]


def resolve_energy(items):
    values = set(items) - {"-", "", "未注明"}
    if not values:
        return "未注明"
    if len(values) == 1:
        return next(iter(values))
    return "新能源（多种动力）" if values <= NEV_TYPES else "多种能源/待核验"


def annotate(sales, specs, approved=()):
    return label(
        sales,
        specs,
        approved,
        resolve_energy,
        SPECS_FILE == DATA / "autohome_vehicle_specs.csv",
        link_aliases=USING_TEACHER,
    )


def load_data():
    if not SALES_FILE.exists() or not SPECS_FILE.exists():
        raise RuntimeError(f"数据文件不存在：{SALES_FILE} 或 {SPECS_FILE}")
    if SPECS_FILE == DATA / "autohome_vehicle_specs.csv":
        import hashlib
        import json

        expected = json.loads(
            (ROOT / "evidence/full/facts.json").read_text(encoding="utf8")
        )["clean"]["sha256"]
        if hashlib.sha256(SPECS_FILE.read_bytes()).hexdigest() != expected:
            raise RuntimeError("分析主表摘要不匹配，请检查清洗文件")
    if USING_TEACHER:
        sales = pd.DataFrame(baseline(), columns=SALES_COLUMNS)
    else:
        sales = pd.read_excel(SALES_FILE, sheet_name="车型销量汇总", engine="openpyxl")
        sales = sales.rename(
            columns={
                "年月": "month",
                "排名": "rank",
                "车型": "vehicle",
                "销量": "sales",
                "厂商": "maker",
                "售价（万元）": "price_range",
                "车型ID": "vehicle_id",
            }
        )
        sales = sales[
            ["month", "rank", "vehicle", "sales", "maker", "price_range", "vehicle_id"]
        ].copy()
    sales["month"] = pd.to_datetime(
        sales["month"].astype(str), format="%Y-%m", errors="coerce"
    )
    sales["sales"] = pd.to_numeric(sales["sales"], errors="coerce")
    sales["rank"] = pd.to_numeric(sales["rank"], errors="coerce")
    sales = sales.dropna(subset=["month", "vehicle", "sales"]).reset_index(drop=True)
    sales["vehicle"] = sales["vehicle"].astype(str).str.strip()
    sales["maker"] = sales["maker"].fillna("未知厂商").astype(str).str.strip()
    sales["energy_type"] = "未匹配"

    usecols = [
        "车型",
        "厂商",
        "级别",
        "能源类型",
        "上市时间",
        "厂商指导价(元)",
        "NEDC纯电续航里程(km)",
    ]
    specs = pd.read_csv(
        SPECS_FILE,
        encoding="gb18030",
        dtype=str,
        usecols=lambda c: c in usecols,
        low_memory=False,
    )
    specs = specs.rename(
        columns={
            "车型": "spec_vehicle",
            "厂商": "spec_maker",
            "级别": "level",
            "能源类型": "energy_type",
            "上市时间": "launch_date",
            "厂商指导价(元)": "guide_price",
            "NEDC纯电续航里程(km)": "range_km",
        }
    )
    specs["base_name"] = specs["spec_vehicle"].map(clean_name)
    specs["spec_maker"] = specs["spec_maker"].fillna("").astype(str).str.strip()
    specs["energy_type"] = specs["energy_type"].fillna("未注明").astype(str).str.strip()
    sales = annotate(sales, specs)
    specs["price_numeric"] = specs["guide_price"].map(parse_price)
    specs["range_numeric"] = pd.to_numeric(specs["range_km"], errors="coerce")
    return sales, specs


RAW_SALES, SPECS = load_data()
EXTENDED = RAW_SALES
APPROVED_SPEC_COUNT = 0
SPEC_REV = ""
ACTIVE = ContextVar("active_version", default="baseline")


@app.middleware("http")
async def scope(request, call_next):
    # 同时打开两个标签页时，各自的选择互不影响，未选时始终使用教师基线。
    flag = ACTIVE.set(
        "extended" if request.headers.get("X-NEV-Version") == "extended" else "baseline"
    )
    try:
        return await call_next(request)
    finally:
        ACTIVE.reset(flag)


def view():
    return EXTENDED if ACTIVE.get() == "extended" else RAW_SALES


def data_label():
    tag = "自动更新版" if ACTIVE.get() == "extended" else "清洗主表"
    if ACTIVE.get() == "extended" and APPROVED_SPEC_COUNT:
        tag += f" · 新增 {APPROVED_SPEC_COUNT} 款 · 参数版本 {SPEC_REV}"
    if USING_TEACHER:
        tag += " · 五月校正及历史核验 · 高值复核版"
    return tag + " · 截至 " + view().month.max().strftime("%Y-%m")


@app.get("/api/versions")
def versions():
    return {
        "baseline": RAW_SALES.month.max().strftime("%Y-%m"),
        "extended": EXTENDED.month.max().strftime("%Y-%m"),
        "approved_specs": APPROVED_SPEC_COUNT,
        "spec_revision": SPEC_REV,
    }


def filtered_sales(energy_type: Optional[str] = None) -> pd.DataFrame:
    SALES = view()
    if not energy_type or energy_type == "全部能源类型":
        return SALES
    if energy_type == "新能源汽车":
        nev = NEV_TYPES
        return SALES[SALES["energy_type"].isin(nev)]
    return SALES[SALES["energy_type"].eq(energy_type)]


def month_text(series: pd.Series) -> list[str]:
    return series.dt.strftime("%Y-%m").tolist()


@app.get("/api/health")
def health():
    SALES = view()
    return {
        "status": "ok",
        "sales_rows": int(len(SALES)),
        "spec_rows": int(len(SPECS))
        + (APPROVED_SPEC_COUNT if ACTIVE.get() == "extended" else 0),
        "months": int(SALES.month.nunique()),
    }


@app.get("/api/filters")
def filters():
    SALES = view()
    energies = sorted(
        x for x in SALES.energy_type.dropna().unique().tolist() if x and x != "未匹配"
    )
    makers = sorted(SALES.maker.dropna().unique().tolist())
    months = sorted(SALES.month.dropna().unique())
    return {
        "energy_types": ["新能源汽车", "全部能源类型"]
        + energies
        + (["未匹配"] if SALES.energy_type.eq("未匹配").any() else []),
        "makers": makers,
        "months": month_text(pd.Series(months)),
    }


@app.get("/api/overview")
def overview(energy_type: Optional[str] = None):
    d = filtered_sales(energy_type)
    if d.empty:
        return {
            "total_sales": 0,
            "vehicle_count": 0,
            "maker_count": 0,
            "latest_month": None,
            "latest_sales": 0,
            "matched_rows": 0,
            "match_rate": 0,
        }
    latest = d.month.max()
    latest_sales = d[d.month.eq(latest)].sales.sum()
    return {
        "total_sales": int(d.sales.sum()),
        "vehicle_count": int(d.vehicle.nunique()),
        "maker_count": int(d.maker.nunique()),
        "latest_month": latest.strftime("%Y-%m"),
        "latest_sales": int(latest_sales),
        "matched_rows": int((~d.energy_type.isin(UNRESOLVED)).sum()),
        "match_rate": round(float((~d.energy_type.isin(UNRESOLVED)).mean() * 100), 2),
        "start_month": d.month.min().strftime("%Y-%m"),
        "end_month": latest.strftime("%Y-%m"),
    }


@app.get("/api/monthly")
def monthly(energy_type: Optional[str] = None):
    d = (
        filtered_sales(energy_type)
        .groupby("month", as_index=False)
        .sales.sum()
        .sort_values("month")
    )
    return {"labels": month_text(d.month), "values": [int(x) for x in d.sales]}


@app.get("/api/top")
def top(
    month: Optional[str] = None,
    energy_type: Optional[str] = None,
    limit: int = Query(10, ge=1, le=50),
):
    d = filtered_sales(energy_type)
    if month:
        try:
            dt = pd.to_datetime(month + "-01")
            d = d[d.month.eq(dt)]
        except Exception:
            raise HTTPException(400, "月份格式应为 YYYY-MM")
    if d.empty:
        return {"month": month, "items": []}
    latest = d.month.max()
    g = (
        d[d.month.eq(latest)]
        .groupby(["vehicle", "maker", "energy_type"], as_index=False)
        .agg(
            sales=("sales", "sum"),
            price_range=(
                "price_range",
                lambda x: (
                    " / ".join(
                        dict.fromkeys(
                            p
                            for p in map(str, x.dropna())
                            if not re.fullmatch(
                                r"0+(?:\.0+)?(?:\s*-\s*0+(?:\.0+)?)?", p
                            )
                        )
                    )
                    or "暂无报价"
                ),
            ),
        )
        .sort_values("sales", ascending=False)
        .head(limit)
    )
    return {
        "month": latest.strftime("%Y-%m"),
        "items": [
            {
                "vehicle": r.vehicle,
                "maker": r.maker,
                "sales": int(r.sales),
                "energy_type": r.energy_type,
                "price_range": str(r.price_range) if pd.notna(r.price_range) else "—",
            }
            for r in g.itertuples()
        ],
    }


@app.get("/api/vehicles")
def vehicles(
    q: str = "",
    energy_type: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
):
    d = filtered_sales(energy_type)
    d = (
        d.groupby(["vehicle", "maker", "energy_type", "month"], as_index=False)
        .sales.sum()
        .sort_values("month")
    )
    g = d.groupby(["vehicle", "maker", "energy_type"], as_index=False).agg(
        total_sales=("sales", "sum"),
        latest_month=("month", "max"),
        latest_sales=("sales", "last"),
    )
    if q:
        g = g[
            g.vehicle.str.contains(re.escape(q), case=False, na=False)
            | g.vehicle.isin(
                [
                    v
                    for k, v in OLD_NAMES.items()
                    if USING_TEACHER and q.casefold() in k.casefold()
                ]
            )
            | g.maker.str.contains(re.escape(q), case=False, na=False)
        ]
    g = g.sort_values("total_sales", ascending=False).head(limit)
    return {
        "items": [
            {
                "vehicle": r.vehicle,
                "maker": r.maker,
                "energy_type": r.energy_type,
                "total_sales": int(r.total_sales),
                "latest_month": r.latest_month.strftime("%Y-%m"),
                "latest_sales": int(r.latest_sales),
            }
            for r in g.itertuples()
        ]
    }


@app.get("/api/energy-distribution")
def energy_distribution():
    SALES = view()
    d = SALES.groupby("energy_type", as_index=False).agg(
        sales=("sales", "sum"), vehicles=("vehicle", "nunique")
    )
    d = d.sort_values("sales", ascending=False).head(12)
    return {
        "labels": d.energy_type.tolist(),
        "sales": [int(x) for x in d.sales],
        "vehicles": [int(x) for x in d.vehicles],
    }


def fit_forecast(values: np.ndarray, horizon: int):
    """Train/test on the last 12 observations, then refit to all data for future values."""
    from sklearn.metrics import mean_absolute_error, mean_squared_error
    from statsmodels.tsa.holtwinters import ExponentialSmoothing
    from statsmodels.tsa.statespace.sarimax import SARIMAX

    def model_predict(train, steps):
        if len(train) >= 36:
            try:
                model = SARIMAX(
                    train,
                    order=(1, 1, 1),
                    seasonal_order=(1, 1, 1, 12),
                    enforce_stationarity=False,
                    enforce_invertibility=False,
                )
                fit = model.fit(disp=False, maxiter=100)
                if not fit.mle_retvals.get("converged", True):
                    raise ValueError("拟合未收敛，使用备选模型")
                return np.maximum(
                    0, np.asarray(fit.forecast(steps=steps), dtype=float)
                ), "SARIMA(1,1,1)(1,1,1,12)"
            except Exception:
                pass
        if len(train) >= 24:
            try:
                model = ExponentialSmoothing(
                    train,
                    trend="add",
                    seasonal="add",
                    seasonal_periods=12,
                    initialization_method="estimated",
                )
                fit = model.fit(optimized=True)
                return np.maximum(
                    0, np.asarray(fit.forecast(steps), dtype=float)
                ), "Holt-Winters（加法季节模型）"
            except Exception:
                pass
        if len(train) >= 12:
            last = np.asarray(train[-12:], dtype=float)
            reps = np.resize(last, steps)
            return np.maximum(0, reps), "季节性朴素基线（最近12个月循环）"
        mean = float(np.mean(train)) if len(train) else 0.0
        return np.maximum(0, np.repeat(mean, steps)), "均值基线（样本不足）"

    n = len(values)
    test_size = min(12, max(1, n // 5)) if n >= 10 else 0
    metrics = None
    if test_size and n - test_size >= 8:
        pred, validation_model = model_predict(values[:-test_size], test_size)
        actual = values[-test_size:]
        mae = float(mean_absolute_error(actual, pred))
        rmse = float(math.sqrt(mean_squared_error(actual, pred)))
        nz = actual != 0
        mape = (
            float(np.mean(np.abs((actual[nz] - pred[nz]) / actual[nz])) * 100)
            if nz.any()
            else None
        )
        metrics = {
            "mae": round(mae, 2),
            "rmse": round(rmse, 2),
            "mape": round(mape, 2) if mape is not None else None,
            "test_months": int(test_size),
            "validation_model": validation_model,
        }
    forecast, model_name = model_predict(values, horizon)
    return forecast, model_name, metrics


@app.get("/api/data-quality")
def data_quality():
    SALES = view()
    return {
        "sales_rows": int(len(SALES)),
        "sales_months": int(SALES.month.nunique()),
        "sales_start": SALES.month.min().strftime("%Y-%m"),
        "sales_end": SALES.month.max().strftime("%Y-%m"),
        "sales_vehicles": int(SALES.vehicle.nunique()),
        "sales_makers": int(SALES.maker.nunique()),
        "spec_rows": int(len(SPECS))
        + (APPROVED_SPEC_COUNT if ACTIVE.get() == "extended" else 0),
        "spec_columns_loaded": 7,
        "energy_matched_rows": int((~SALES.energy_type.isin(UNRESOLVED)).sum()),
        "multi_rank_groups": int(
            (SALES.groupby(["vehicle", "maker", "month"]).size() > 1).sum()
        ),
        "energy_match_rate": round(
            float((~SALES.energy_type.isin(UNRESOLVED)).mean() * 100), 2
        ),
        "energy_types": SALES.energy_type.value_counts().head(15).to_dict(),
        "warnings": [
            "同时核对车系、厂商和月份。缺少上市时间时可依据历史存档月判定动力，未匹配记录不推断。",
            "按车型取最近连续月份建模，缺月不补零。新能源计数限于参数表可归类的样本。",
            "油电并存的车系单列待核验。历史同销量缺项已按月核对，同月同厂商的不同编号分列。排名为清洗后的顺序。",
        ],
    }


FRONTEND = ROOT / "frontend"
app.mount("/static", StaticFiles(directory=FRONTEND), name="static")


@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")


# -------------------- 扩展功能：账户、数据集管理、模型对比与实验导出 --------------------
import hashlib
import hmac
import json
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from io import BytesIO

from fastapi import Depends, File, Header, UploadFile
from fastapi.responses import StreamingResponse

DB_FILE = Path(os.getenv("NEV_DB_FILE", ROOT / "data" / "system.db"))
UPLOAD_DIR = ROOT / "data" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def db_conn():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db_conn() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            salt TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'analyst',
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            expires_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS datasets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            original_name TEXT NOT NULL,
            stored_name TEXT NOT NULL,
            file_type TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            uploaded_by INTEGER NOT NULL,
            uploaded_at TEXT NOT NULL,
            row_count INTEGER,
            status TEXT NOT NULL DEFAULT '待校验'
        );
        CREATE TABLE IF NOT EXISTS forecast_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            vehicle TEXT NOT NULL,
            energy_type TEXT,
            horizon INTEGER NOT NULL,
            algorithm TEXT NOT NULL,
            metrics_json TEXT,
            result_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'private',
            created_at TEXT NOT NULL
        );
        """)
        # 兼容旧版数据库：为既有用户、实验记录补齐字段并迁移旧角色。
        user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "is_active" not in user_cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1"
            )
        conn.execute("UPDATE users SET role='viewer' WHERE role='user'")
        run_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(forecast_runs)").fetchall()
        }
        if "status" not in run_cols:
            conn.execute(
                "ALTER TABLE forecast_runs ADD COLUMN status TEXT NOT NULL DEFAULT 'private'"
            )


init_db()


def _password_hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), 240000
    ).hex()


def current_user(authorization: Optional[str] = Header(default=None)):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "请先登录")
    token = authorization.split(" ", 1)[1].strip()
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with db_conn() as conn:
        row = conn.execute(
            "SELECT u.id,u.username,u.role,u.is_active,s.expires_at FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?",
            (token_hash,),
        ).fetchone()
    if not row or datetime.fromisoformat(row["expires_at"]) < datetime.now(
        timezone.utc
    ):
        raise HTTPException(401, "登录已过期，请重新登录")
    if not row["is_active"]:
        raise HTTPException(403, "账号已被管理员停用")
    return {"id": row["id"], "username": row["username"], "role": row["role"]}


def require_roles(*roles):
    def checker(user=Depends(current_user)):
        if user["role"] not in roles:
            raise HTTPException(403, "当前角色没有执行该操作的权限")
        return user

    return checker


require_admin = require_roles("admin")
require_analyst = require_roles("admin", "analyst")


def observation_log(vehicle, energy_type, series):
    d = filtered_sales(energy_type)
    d = d[d.vehicle.eq(query_name(vehicle)) & d.month.isin(series.index)].sort_values(
        ["month", "rank"]
    )
    return [
        {
            "月份": r.month.strftime("%Y-%m"),
            "排名": int(r.rank) if pd.notna(r.rank) else None,
            "厂商": r.maker,
            "销量": int(r.sales),
            "能源类别": r.energy_type,
            "依据及生效月": r.energy_note,
        }
        for r in d.itertuples()
    ]


def time_scope(series):
    last = series.index.max()
    cutoff = view().month.max()
    stale = last < cutoff
    current = pd.Timestamp.now(tz="Asia/Shanghai").strftime("%Y-%m")
    start = (last + pd.offsets.MonthBegin(1)).strftime("%Y-%m")
    desc = f"车系最后观测 {last:%Y-%m}，数据截至 {cutoff:%Y-%m}。"
    if stale:
        desc += "当前仅可做历史回测，末月缺失不能推断为零销量或停售。"
    elif start < current:
        desc += f"当前为 {current}，从 {start} 起的样本外推包含已过去的月份，请勿当作实时预测或实际销量。"
    else:
        desc += f"自 {start} 起按月外推。"
    return dict(
        mode="历史回测" if stale else "样本外推",
        stale=bool(stale),
        last_observation=last.strftime("%Y-%m"),
        as_of=cutoff.strftime("%Y-%m"),
        date_note=desc,
    )


@app.get("/api/forecast")
def forecast(
    vehicle: str,
    horizon: int = Query(6, ge=1, le=12),
    energy_type: Optional[str] = None,
    user=Depends(require_analyst),
):
    d = filtered_sales(energy_type)
    d = d[d.vehicle.eq(query_name(vehicle))]
    if d.empty:
        raise HTTPException(404, "没有找到该车型在当前能源类型筛选下的销量记录")
    series = _series_for_vehicle(vehicle, energy_type)
    scope = time_scope(series)
    if scope["stale"]:
        raise HTTPException(409, scope["date_note"] + "请进入算法对比查看回测。")
    values = series.astype(float).values
    if len(values) < 8:
        raise HTTPException(400, "该车型历史月份少于8个月，暂不适合进行可靠预测")
    forecast_values, model_name, metrics = fit_forecast(values, horizon)
    future_idx = pd.date_range(
        series.index.max() + pd.offsets.MonthBegin(1), periods=horizon, freq="MS"
    )
    return {
        "vehicle": vehicle,
        **scope,
        "model": model_name,
        "energy_type": energy_type,
        "history_labels": month_text(pd.Series(series.index)),
        "history_values": [int(x) for x in values],
        "observations": observation_log(vehicle, energy_type, series),
        "forecast_labels": month_text(pd.Series(future_idx)),
        "forecast_values": [int(round(max(0, x))) for x in forecast_values],
        "metrics": metrics,
        "note": scope["date_note"]
        + data_label()
        + "。预测结果为基于历史销量的统计估计，不代表实际销量承诺；从该车系最近连续月份末起算。绿色虚线代表预测，蓝线代表观察值。",
    }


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
        "user": {"id": row["id"], "username": row["username"], "role": row["role"]},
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
    return {"items": [dict(r) for r in rows], "roles": ["admin", "analyst", "viewer"]}


@app.patch("/api/admin/users/{user_id}")
def update_user(user_id: int, payload: dict, user=Depends(require_admin)):
    role = payload.get("role")
    active = payload.get("is_active")
    allowed = {"admin", "analyst", "viewer"}
    with db_conn() as conn:
        target = conn.execute(
            "SELECT id,username,role,is_active FROM users WHERE id=?", (user_id,)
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
        new_active = int(bool(active)) if active is not None else target["is_active"]
        # 防止停用或降级最后一个可用管理员。
        if target["role"] == "admin" and (new_role != "admin" or not new_active):
            admins = conn.execute(
                "SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1"
            ).fetchone()[0]
            if admins <= 1:
                raise HTTPException(400, "系统至少需要保留一名启用状态的管理员")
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
async def upload_dataset(file: UploadFile = File(...), user=Depends(require_analyst)):
    name = Path(file.filename or "dataset").name
    suffix = Path(name).suffix.lower()
    if suffix not in {".csv", ".xlsx"}:
        raise HTTPException(400, "仅支持 CSV 和 XLSX 文件")
    content = await file.read(50 * 1024 * 1024 + 1)
    if not content or len(content) > 50 * 1024 * 1024:
        raise HTTPException(400, "文件为空或超过50MB限制")
    stored = f"{datetime.now().strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(4)}{suffix}"
    target = UPLOAD_DIR / stored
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
def review_dataset(dataset_id: int, payload: dict, user=Depends(require_admin)):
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
        conn.execute("UPDATE datasets SET status=? WHERE id=?", (status, dataset_id))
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
    (UPLOAD_DIR / row["stored_name"]).unlink(missing_ok=True)
    return {"deleted": dataset_id}


def _series_for_vehicle(vehicle: str, energy_type: Optional[str]):
    d = filtered_sales(energy_type)
    d = d[d.vehicle.eq(query_name(vehicle))]
    if d.empty:
        raise HTTPException(404, "没有找到该车型在当前能源类型筛选下的销量记录")
    series = d.groupby("month").sales.sum().sort_index()
    full_idx = pd.date_range(series.index.min(), series.index.max(), freq="MS")
    full = series.reindex(full_idx)
    gaps = np.flatnonzero(full.isna())
    return full.iloc[gaps[-1] + 1 if gaps.size else 0 :].astype(float)


def _lag_matrix(values: np.ndarray, max_lag: int = 12):
    X, y = [], []
    for i in range(max_lag, len(values)):
        hist = values[:i]
        X.append(
            [hist[-lag] for lag in (1, 2, 3, 6, 12)]
            + [
                float(np.mean(hist[-3:])),
                float(np.mean(hist[-6:])),
                float(np.mean(hist[-12:])),
            ]
        )
        y.append(values[i])
    return np.asarray(X), np.asarray(y)


def _recursive_ml(train: np.ndarray, steps: int, kind: str):
    from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor

    if kind == "XGBoost":
        try:
            from xgboost import XGBRegressor
        except (ImportError, OSError):
            raise ValueError(
                "未安装可选依赖 xgboost；可执行 pip install xgboost 后启用"
            )
        model = XGBRegressor(
            n_estimators=160,
            max_depth=4,
            learning_rate=0.04,
            subsample=0.85,
            colsample_bytree=0.9,
            objective="reg:squarederror",
            random_state=42,
            n_jobs=4,
        )
    else:
        model = (
            RandomForestRegressor(
                n_estimators=180,
                max_depth=7,
                min_samples_leaf=2,
                random_state=42,
                n_jobs=2,
            )
            if kind == "随机森林"
            else HistGradientBoostingRegressor(
                max_iter=120,
                learning_rate=0.06,
                max_leaf_nodes=15,
                min_samples_leaf=3,
                l2_regularization=1.0,
                random_state=42,
            )
        )
    X, y = _lag_matrix(train)
    if len(y) < 8:
        raise ValueError("可用于机器学习训练的滞后样本不足")
    model.fit(X, y)
    history = list(map(float, train))
    out = []
    for _ in range(steps):
        features = np.array(
            [
                [history[-lag] for lag in (1, 2, 3, 6, 12)]
                + [
                    float(np.mean(history[-3:])),
                    float(np.mean(history[-6:])),
                    float(np.mean(history[-12:])),
                ]
            ]
        )
        pred = max(0.0, float(model.predict(features)[0]))
        out.append(pred)
        history.append(pred)
    return np.asarray(out)


def _predict_named(values: np.ndarray, steps: int, name: str, issues=None):
    if name == "季节性朴素":
        return (
            np.resize(values[-12:], steps)
            if len(values) >= 12
            else np.repeat(float(np.mean(values)), steps)
        )
    if name == "移动平均":
        window = min(3, len(values))
        return np.repeat(float(np.mean(values[-window:])), steps)
    if name == "Holt-Winters":
        if len(values) < 24:
            raise ValueError("至少需要24个月历史数据")
        from statsmodels.tsa.holtwinters import ExponentialSmoothing

        fit = ExponentialSmoothing(
            values,
            trend="add",
            seasonal="add",
            seasonal_periods=12,
            initialization_method="estimated",
        ).fit(optimized=True)
        if issues is not None and not getattr(fit, "mle_retvals", {}).get(
            "converged", True
        ):
            issues.append("拟合未收敛")
        return np.maximum(0, np.asarray(fit.forecast(steps), dtype=float))
    if name == "ARIMA":
        if len(values) < 18:
            raise ValueError("至少需要18个月历史数据")
        from statsmodels.tsa.arima.model import ARIMA

        fit = ARIMA(values, order=(1, 1, 1)).fit()
        if issues is not None and not getattr(fit, "mle_retvals", {}).get(
            "converged", True
        ):
            issues.append("拟合未收敛")
        return np.maximum(0, np.asarray(fit.forecast(steps), dtype=float))
    if name == "SARIMA":
        if len(values) < 36:
            raise ValueError("至少需要36个月历史数据")
        from statsmodels.tsa.statespace.sarimax import SARIMAX

        fit = SARIMAX(
            values,
            order=(1, 1, 1),
            seasonal_order=(1, 1, 1, 12),
            enforce_stationarity=False,
            enforce_invertibility=False,
        ).fit(disp=False, maxiter=100)
        if issues is not None and not getattr(fit, "mle_retvals", {}).get(
            "converged", True
        ):
            issues.append("拟合未收敛")
        return np.maximum(0, np.asarray(fit.forecast(steps), dtype=float))
    if name in {"随机森林", "梯度提升树", "XGBoost"}:
        if len(values) < 24:
            raise ValueError("至少需要24个月历史数据")
        return _recursive_ml(values, steps, name)
    raise ValueError("未知算法")


def _metrics(actual: np.ndarray, pred: np.ndarray):
    from sklearn.metrics import mean_absolute_error, mean_squared_error

    nz = actual != 0
    return {
        "mae": round(float(mean_absolute_error(actual, pred)), 3),
        "rmse": round(float(np.sqrt(mean_squared_error(actual, pred))), 3),
        "mape": round(
            float(np.mean(np.abs((actual[nz] - pred[nz]) / actual[nz])) * 100), 3
        )
        if nz.any()
        else None,
        "smape": round(
            float(
                np.mean(
                    2 * np.abs(pred - actual) / (np.abs(actual) + np.abs(pred) + 1e-9)
                )
                * 100
            ),
            3,
        ),
    }


@app.get("/api/compare")
def compare_models(
    vehicle: str,
    horizon: int = Query(6, ge=1, le=12),
    energy_type: Optional[str] = None,
    user=Depends(require_analyst),
):
    series = _series_for_vehicle(vehicle, energy_type)
    scope = time_scope(series)
    values = series.to_numpy(dtype=float)
    test_size = min(12, max(3, len(values) // 5))
    if len(values) - test_size < 18:
        raise HTTPException(
            400,
            scope["date_note"]
            + "历史数据不足，至少需要22个连续月份记录才能进行统一算法对比",
        )
    train, actual = values[:-test_size], values[-test_size:]
    names = [
        "季节性朴素",
        "移动平均",
        "Holt-Winters",
        "ARIMA",
        "SARIMA",
        "随机森林",
        "梯度提升树",
        "XGBoost",
    ]
    results = []
    for name in names:
        try:
            issues = []
            pred = _predict_named(train, test_size, name, issues)
            m = _metrics(actual, pred)
            future = (
                [] if scope["stale"] else _predict_named(values, horizon, name, issues)
            )
            results.append(
                {
                    "algorithm": name,
                    **m,
                    "forecast": [int(round(x)) for x in future],
                    "validation_forecast": [int(round(x)) for x in pred],
                    "status": "拟合未收敛，仅展示" if issues else "成功",
                }
            )
        except Exception as exc:
            results.append(
                {
                    "algorithm": name,
                    "mae": None,
                    "rmse": None,
                    "mape": None,
                    "smape": None,
                    "forecast": [],
                    "validation_forecast": [],
                    "status": f"不可用：{str(exc)[:90]}",
                }
            )
    valid = [x for x in results if x["mae"] is not None and x["status"] == "成功"]
    best = min(valid, key=lambda x: x["rmse"]) if valid else None
    labels = month_text(
        pd.Series(
            pd.date_range(
                series.index.max() + pd.offsets.MonthBegin(1),
                periods=horizon,
                freq="MS",
            )
        )
    )
    result = {
        "version": data_label(),
        "energy_type": energy_type,
        "vehicle": vehicle,
        "horizon": horizon,
        "test_months": test_size,
        "history_months": len(values),
        "history_labels": month_text(pd.Series(series.index)),
        "history_values": [int(x) for x in values],
        "observations": observation_log(vehicle, energy_type, series),
        **scope,
        "forecast_labels": [] if scope["stale"] else labels,
        "results": results,
        "best_by_rmse": best["algorithm"] if best else None,
        "protocol": scope["date_note"]
        + "按时间顺序留出最近月份作为测试集；所有算法使用相同训练/测试切分；MAE、RMSE越低越好，MAPE仅对真实值非零月份计算，另报告sMAPE。明确报告未收敛的模型仅展示，不参与选择。",
    }
    return result


@app.post("/api/forecast-runs")
def save_forecast_run(payload: dict, user=Depends(require_analyst)):
    if (
        not isinstance(payload.get("comparison", {}), dict)
        or payload.get("comparison", {}).get("version", data_label()) != data_label()
    ):
        raise HTTPException(409, "数据版本已变化，请重新对比")
    if not isinstance(payload.get("metrics", {}), dict):
        raise HTTPException(400, "模型指标格式错误")
    comp = payload.get("comparison", {})
    model = payload.get("vehicle", "")
    energy = payload.get("energy_type")
    steps = payload.get("horizon", 6)
    if not isinstance(steps, int) or not 1 <= steps <= 12:
        raise HTTPException(400, "外推期数应为1至12")
    series = _series_for_vehicle(model, energy)
    scope = time_scope(series)
    expected = (
        []
        if scope["stale"]
        else [
            (series.index.max() + pd.offsets.MonthBegin(i + 1)).strftime("%Y-%m")
            for i in range(steps)
        ]
    )
    if comp and (
        comp.get("vehicle") != model
        or comp.get("energy_type") != energy
        or comp.get("forecast_labels") != expected
        or comp.get("history_labels") != month_text(pd.Series(series.index))
        or comp.get("mode") != scope["mode"]
    ):
        raise HTTPException(409, "车型、筛选或月份已变更，请重新对比")
    if scope["stale"] and (
        not comp
        or payload.get("metrics", {}).get("forecast")
        or any(
            x.get("forecast") for x in comp.get("results", []) if isinstance(x, dict)
        )
    ):
        raise HTTPException(409, scope["date_note"])
    payload.update(scope)
    payload["version"] = data_label()
    with db_conn() as conn:
        cur = conn.execute(
            "INSERT INTO forecast_runs(user_id,vehicle,energy_type,horizon,algorithm,metrics_json,result_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                user["id"],
                payload.get("vehicle", ""),
                payload.get("energy_type"),
                int(payload.get("horizon", 6)),
                payload.get("algorithm", ""),
                json.dumps(payload.get("metrics", {}), ensure_ascii=False),
                json.dumps(payload, ensure_ascii=False),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        rid = cur.lastrowid
    return {"id": rid, "saved": True}


@app.get("/api/forecast-runs")
def forecast_runs(user=Depends(current_user)):
    with db_conn() as conn:
        if user["role"] == "admin":
            rows = conn.execute(
                "SELECT f.id,f.user_id,u.username,f.vehicle,f.energy_type,f.horizon,f.algorithm,f.metrics_json,f.result_json,f.status,f.created_at FROM forecast_runs f JOIN users u ON u.id=f.user_id ORDER BY f.id DESC LIMIT 200"
            ).fetchall()
        elif user["role"] == "analyst":
            rows = conn.execute(
                "SELECT f.id,f.user_id,u.username,f.vehicle,f.energy_type,f.horizon,f.algorithm,f.metrics_json,f.result_json,f.status,f.created_at FROM forecast_runs f JOIN users u ON u.id=f.user_id WHERE f.user_id=? ORDER BY f.id DESC LIMIT 100",
                (user["id"],),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT f.id,f.user_id,u.username,f.vehicle,f.energy_type,f.horizon,f.algorithm,f.metrics_json,f.result_json,f.status,f.created_at FROM forecast_runs f JOIN users u ON u.id=f.user_id WHERE f.status='published' ORDER BY f.id DESC LIMIT 100"
            ).fetchall()
    return {
        "items": [
            {
                **dict(r),
                "metrics": json.loads(r["metrics_json"] or "{}"),
                "result": json.loads(r["result_json"] or "{}"),
            }
            for r in rows
        ]
    }


@app.patch("/api/admin/forecast-runs/{run_id}/publish")
def publish_forecast_run(run_id: int, payload: dict, user=Depends(require_admin)):
    published = bool(payload.get("published", True))
    status = "published" if published else "private"
    with db_conn() as conn:
        row = conn.execute(
            "SELECT id FROM forecast_runs WHERE id=?", (run_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "实验记录不存在")
        conn.execute("UPDATE forecast_runs SET status=? WHERE id=?", (status, run_id))
    return {"id": run_id, "status": status}


@app.get("/api/experiment/export.xlsx")
def export_experiment(
    vehicle: str,
    horizon: int = Query(6, ge=1, le=12),
    energy_type: Optional[str] = None,
    user=Depends(require_analyst),
):
    result = compare_models(vehicle, horizon, energy_type, user)
    rows = [
        {k: r.get(k) for k in ("algorithm", "mae", "rmse", "mape", "smape", "status")}
        for r in result["results"]
    ]
    if energy_type and energy_type not in filters()["energy_types"]:
        raise HTTPException(400, "能源类型不正确")
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        pd.DataFrame(rows).to_excel(writer, sheet_name="算法对比", index=False)
        pd.DataFrame(
            [
                {
                    "数据版本": result["version"],
                    "模式": result["mode"],
                    "说明": result["date_note"],
                    "车型": vehicle,
                    "筛选": energy_type or "全部",
                    "测试期起": result["history_labels"][-result["test_months"]],
                    "测试期止": result["history_labels"][-1],
                }
            ]
        ).to_excel(writer, sheet_name="实验条件", index=False)
        pd.DataFrame(
            [
                {"月份": month, "真实销量": y, "算法": r["algorithm"], "回测预测": pred}
                for r in result["results"]
                for month, y, pred in zip(
                    result["history_labels"][-result["test_months"] :],
                    result["history_values"][-result["test_months"] :],
                    r["validation_forecast"],
                )
            ]
        ).to_excel(writer, sheet_name="回测明细", index=False)
        pd.DataFrame(result["observations"]).to_excel(
            writer, sheet_name="销量与能源依据", index=False
        )
        if result["forecast_labels"]:
            pd.DataFrame(
                [
                    {"月份": month, "算法": r["algorithm"], "预测销量": value}
                    for r in result["results"]
                    if r["forecast"]
                    for month, value in zip(result["forecast_labels"], r["forecast"])
                ]
            ).to_excel(writer, sheet_name="样本外推", index=False)
            pd.DataFrame(
                {"月份": result["forecast_labels"], "预测车型": [vehicle] * horizon}
            ).to_excel(writer, sheet_name="预测月份", index=False)
        pd.DataFrame(
            {"月份": result["history_labels"], "历史销量": result["history_values"]}
        ).to_excel(writer, sheet_name="历史数据", index=False)
    output.seek(0)
    headers = {
        "Content-Disposition": "attachment; filename*=UTF-8''nev_experiment_report.xlsx"
    }
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=headers,
    )


@app.get("/api/experiment/report.md")
def experiment_report(
    vehicle: str,
    horizon: int = Query(6, ge=1, le=12),
    energy_type: Optional[str] = None,
    user=Depends(require_analyst),
):
    result = compare_models(vehicle, horizon, energy_type, user)
    valid = [r for r in result["results"] if r["mae"] is not None]
    lines = [
        "# 新能源汽车市场需求预测实验报告",
        "",
        f"数据版本为 {data_label()}。五月对照表用于车系历史衔接，月销量保留来源记录。售价不参与模型拟合。",
        "",
        f"样本范围为 {energy_type or '全部能源类型'}，使用销量作为需求的近似指标。",
        "",
        f"训练期从 {result['history_labels'][0]} 至 {result['history_labels'][-result['test_months'] - 1]}，测试期从 {result['history_labels'][-result['test_months']]} 至 {result['history_labels'][-1]}。",
        "",
        f"- 实验对象：{vehicle}",
        f"- 历史样本：{result['history_months']}个月",
        f"- {result['mode']}。{result['date_note']}",
        f"- 回测测试集：最近{result['test_months']}个月",
        "",
        "## 实验方法",
        result["protocol"],
        "",
        "## 算法对比结果",
        "",
        "| 算法 | MAE | RMSE | MAPE(%) | sMAPE(%) | 状态 |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for r in result["results"]:
        lines.append(
            f"| {r['algorithm']} | {r['mae'] if r['mae'] is not None else '—'} | {r['rmse'] if r['rmse'] is not None else '—'} | {r['mape'] if r['mape'] is not None else '—'} | {r['smape'] if r['smape'] is not None else '—'} | {r['status']} |"
        )
    lines += [
        "",
        "## 当前回测表现",
        f"在本次时间切分下，RMSE最低的可用算法为：**{result['best_by_rmse'] or '暂无可用算法'}**。该结论仅适用于当前车型、数据版本与测试区间，不代表对其他车型或未来期间具有同样效果。",
        "",
        "## 样本外推",
        "| 月份 | 预测算法结果 |",
        "|---|---:|",
    ]
    if not result["forecast_labels"]:
        lines = lines[:-3] + ["仅进行历史回测，无外推区间。"]
    if result["best_by_rmse"]:
        best = next(x for x in valid if x["algorithm"] == result["best_by_rmse"])
        lines += [
            f"| {m} | {v:,} |"
            for m, v in zip(result["forecast_labels"], best["forecast"])
        ]
    lines += [
        "",
        "## 数据限制与解释",
        f"本次使用 {len(result['observations'])} 条榜单记录，汇总为 {result['history_months']} 个连续月份。历史同名不同编号的重叠记录已分列，同销量的先后顺序仅供展示。",
        "本实验基于上传的车型月度销量排名数据，并通过车型与汽车之家参数表匹配能源类型。未匹配记录不推断为新能源汽车；只保留最后一段连续观测，上市、停售、改款及排名缺失可能影响结果。MAPE排除真实销量为0的月份，建议同时报告MAE、RMSE和sMAPE。模型参数为当前系统预设值，尚未进行全局网格搜索。",
        "",
        "## 论文使用提示",
        "请在论文中说明数据来源、筛选条件、训练/测试时间边界、模型参数与指标定义。测试期的误差只反映该时间段内的表现。",
    ]
    content = "\n".join(lines)
    return StreamingResponse(
        BytesIO(content.encode("utf-8-sig")),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''nev_experiment_report.md"
        },
    )


# Import after core app/auth/database initialization to register update-centre routes.
from . import full_api as _full_api  # noqa: F401
from . import update_center as _update_center
