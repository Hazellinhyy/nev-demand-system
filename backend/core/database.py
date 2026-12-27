from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

from .config import get_db_file


def inserted_id(cursor: sqlite3.Cursor) -> int:
    """读取单行 INSERT 的主键，异常时由调用方的写事务回滚。"""
    if cursor.rowcount != 1 or cursor.lastrowid is None:
        raise sqlite3.IntegrityError("未能写入并取得唯一记录编号")
    return cursor.lastrowid


def is_database_busy(exc: Exception) -> bool:
    """只识别写锁争用，不把文件、权限或其他 I/O 故障当作可重试错误。"""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    # 扩展错误码的低 8 位是主码。部分 Python 版本只提供错误文字。
    code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
    return code in (5, 6) or str(exc) in ("database is locked", "database table is locked")


class _ScopedConnection(sqlite3.Connection):
    """连接上下文拥有文件句柄。SQLite 默认退出上下文时只提交或回滚。"""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def db_conn(db_path: Optional[Path] = None) -> sqlite3.Connection:
    """建立 SQLite 连接，配置 busy_timeout=5000ms 并启用按列名访问的 sqlite3.Row。"""
    target = Path(db_path) if db_path is not None else get_db_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=30.0, factory=_ScopedConnection)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn
    except BaseException:
        conn.close()
        raise
