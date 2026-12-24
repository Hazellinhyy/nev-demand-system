from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "raw"
FRONTEND = ROOT / "frontend"

PROFILE = os.getenv("NEV_PROFILE", "local")
if PROFILE not in {"local", "demo", "dev"}:
    raise ValueError("NEV_PROFILE 仅支持 local、demo、dev")
STATE_DIR = ROOT / "data"
if PROFILE != "local":
    STATE_DIR = STATE_DIR / "runtime" / PROFILE
PORT = int(os.getenv("NEV_PORT", {"local": "8000", "demo": "8002", "dev": "8001"}[PROFILE]))
if not 1 <= PORT <= 65535:
    raise ValueError("NEV_PORT 必须在 1 至 65535 之间")
SALES_FILE = Path(os.getenv("SALES_FILE", DATA / "monthly_vehicle_sales.xlsx"))
SPECS_FILE = Path(os.getenv("SPECS_FILE", DATA / "autohome_vehicle_specs.csv"))
DB_FILE = Path(os.getenv("NEV_DB_FILE", STATE_DIR / "system.db"))
UPLOAD_DIR = Path(os.getenv("NEV_UPLOAD_DIR", DB_FILE.parent / "uploads"))
UPDATES_DIR = Path(os.getenv("NEV_UPDATES_DIR", DB_FILE.parent / "updates"))
BACKUP_DIR = Path(os.getenv("NEV_BACKUP_DIR", DB_FILE.parent / "backups"))
LOG_DIR = Path(os.getenv("NEV_LOG_DIR", DB_FILE.parent / "logs"))
RESEARCH_DIR = Path(os.getenv("NEV_RESEARCH_DIR", ROOT / "data" / "research"))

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
