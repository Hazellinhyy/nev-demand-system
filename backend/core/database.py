from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import List, Optional

from .config import get_db_file


def db_conn(db_path: Optional[Path] = None) -> sqlite3.Connection:
    """建立 SQLite 连接，配置 busy_timeout=5000ms 并启用按列名访问的 sqlite3.Row。"""
    target = Path(db_path) if db_path is not None else get_db_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_db(db_path: Optional[Path] = None) -> List[str]:
    """通过增量迁移执行器幂等初始化或升级全部业务表，并记录 schema_migrations 版本。"""
    from ..db.migrator import run_migrations

    return run_migrations(db_path)
