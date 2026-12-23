from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "raw"
FRONTEND = ROOT / "frontend"

SALES_FILE = Path(os.getenv("SALES_FILE", DATA / "monthly_vehicle_sales.xlsx"))
SPECS_FILE = Path(os.getenv("SPECS_FILE", DATA / "autohome_vehicle_specs.csv"))
DB_FILE = Path(os.getenv("NEV_DB_FILE", ROOT / "data" / "system.db"))
UPLOAD_DIR = ROOT / "data" / "uploads"

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
ALLOWED_ROLES = ("admin", "analyst", "viewer")


def get_db_file() -> Path:
    """获取当前 SQLite 数据库路径，兼容测试中对 backend.main.DB_FILE 的 monkeypatch。"""
    main_mod = sys.modules.get("backend.main")
    if main_mod is not None and hasattr(main_mod, "DB_FILE"):
        return Path(getattr(main_mod, "DB_FILE"))
    return DB_FILE


def get_upload_dir() -> Path:
    """获取当前上传归档目录，兼容测试中对 backend.main.UPLOAD_DIR 的 monkeypatch。"""
    main_mod = sys.modules.get("backend.main")
    if main_mod is not None and hasattr(main_mod, "UPLOAD_DIR"):
        return Path(getattr(main_mod, "UPLOAD_DIR"))
    return UPLOAD_DIR


def get_sales_file() -> Path:
    """获取当前主销量文件路径，兼容对 backend.main.SALES_FILE 的覆写。"""
    main_mod = sys.modules.get("backend.main")
    if main_mod is not None and hasattr(main_mod, "SALES_FILE"):
        return Path(getattr(main_mod, "SALES_FILE"))
    return SALES_FILE


def get_specs_file() -> Path:
    """获取当前汽车之家清洗主表路径，兼容对 backend.main.SPECS_FILE 的覆写。"""
    main_mod = sys.modules.get("backend.main")
    if main_mod is not None and hasattr(main_mod, "SPECS_FILE"):
        return Path(getattr(main_mod, "SPECS_FILE"))
    return SPECS_FILE
