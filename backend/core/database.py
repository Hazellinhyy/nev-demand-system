from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

from .config import get_db_file


def db_conn(db_path: Optional[Path] = None) -> sqlite3.Connection:
    """建立 SQLite 连接并启用按列名访问的 sqlite3.Row。"""
    target = Path(db_path) if db_path is not None else get_db_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Optional[Path] = None) -> None:
    """幂等初始化核心业务表（users, sessions, datasets, forecast_runs, audit_logs）并兼容旧库字段。"""
    with db_conn(db_path) as conn:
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
            status TEXT NOT NULL DEFAULT '待校验',
            sha256 TEXT,
            source_type TEXT NOT NULL DEFAULT '上传归档',
            columns_json TEXT,
            reviewed_by TEXT,
            reviewed_at TEXT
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
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_id INTEGER,
            actor_username TEXT NOT NULL,
            action TEXT NOT NULL,
            target_type TEXT NOT NULL,
            target_id TEXT NOT NULL,
            result TEXT NOT NULL,
            detail TEXT,
            created_at TEXT NOT NULL
        );
        """)
        # 兼容旧版数据库：为既有用户、数据集、实验记录补齐字段并迁移旧角色。
        user_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()
        }
        if "is_active" not in user_cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1"
            )
        conn.execute("UPDATE users SET role='viewer' WHERE role='user'")

        dataset_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(datasets)").fetchall()
        }
        if "sha256" not in dataset_cols:
            conn.execute("ALTER TABLE datasets ADD COLUMN sha256 TEXT")
        if "source_type" not in dataset_cols:
            conn.execute(
                "ALTER TABLE datasets ADD COLUMN source_type TEXT NOT NULL DEFAULT '上传归档'"
            )
        if "columns_json" not in dataset_cols:
            conn.execute("ALTER TABLE datasets ADD COLUMN columns_json TEXT")
        if "reviewed_by" not in dataset_cols:
            conn.execute("ALTER TABLE datasets ADD COLUMN reviewed_by TEXT")
        if "reviewed_at" not in dataset_cols:
            conn.execute("ALTER TABLE datasets ADD COLUMN reviewed_at TEXT")

        run_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(forecast_runs)").fetchall()
        }
        if "status" not in run_cols:
            conn.execute(
                "ALTER TABLE forecast_runs ADD COLUMN status TEXT NOT NULL DEFAULT 'private'"
            )
