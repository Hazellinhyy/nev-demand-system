from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "raw"
WEB_DIST = ROOT / "web" / "dist"

PROFILE = os.getenv("NEV_PROFILE", "local")
if PROFILE not in {"local", "demo", "dev", "showcase"}:
    raise ValueError("NEV_PROFILE 仅支持 local、demo、dev、showcase")
STATE_DIR = ROOT / "data"
if PROFILE != "local":
    STATE_DIR = STATE_DIR / "runtime" / PROFILE
PORT = int(
    os.getenv(
        "NEV_PORT", {"local": "8000", "demo": "8002", "dev": "8001", "showcase": "8003"}[PROFILE]
    )
)
if not 1 <= PORT <= 65535:
    raise ValueError("NEV_PORT 必须在 1 至 65535 之间")
SALES_FILE = Path(os.getenv("SALES_FILE", DATA / "monthly_vehicle_sales.xlsx"))
SPECS_FILE = Path(os.getenv("SPECS_FILE", DATA / "autohome_vehicle_specs.csv"))
DB_FILE = Path(os.getenv("NEV_DB_FILE", STATE_DIR / "system.db"))
# 仅本进程初始化答辩账号成功后登记，不从端口、环境变量或请求推断。
SHOWCASE_DB: Path | None = None
DESKTOP_DB: Path | None = None
UPLOAD_DIR = Path(os.getenv("NEV_UPLOAD_DIR", DB_FILE.parent / "uploads"))
UPDATES_DIR = Path(os.getenv("NEV_UPDATES_DIR", DB_FILE.parent / "updates"))
BACKUP_DIR = Path(os.getenv("NEV_BACKUP_DIR", DB_FILE.parent / "backups"))
LOG_DIR = Path(os.getenv("NEV_LOG_DIR", DB_FILE.parent / "logs"))
RESEARCH_DIR = Path(os.getenv("NEV_RESEARCH_DIR", ROOT / "data" / "research"))

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
ALLOWED_ROLES = ("admin", "analyst", "viewer")


def get_db_file() -> Path:
    return Path(DB_FILE)


def is_showcase() -> bool:
    return PROFILE == "showcase" and SHOWCASE_DB == get_db_file()


def is_desktop() -> bool:
    return is_showcase() and DESKTOP_DB == get_db_file()


def desktop_dir() -> Path:
    # 各端口有独立的实例锁，避免两个调度线程共写计划。
    return STATE_DIR / ("desktop" if PORT == 8003 else f"desktop-{PORT}")


def get_upload_dir() -> Path:
    return Path(UPLOAD_DIR)


def get_sales_file() -> Path:
    return Path(SALES_FILE)


def get_specs_file() -> Path:
    return Path(SPECS_FILE)
