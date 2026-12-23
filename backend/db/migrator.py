from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Union

from ..core.config import ROOT, get_db_file, get_upload_dir

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
DEFAULT_BACKUP_ROOT = ROOT / "data" / "backups"

CORE_TABLES = (
    "users",
    "sessions",
    "datasets",
    "forecast_runs",
    "ev_snapshots",
    "ev_runs",
    "ev_config",
    "ah_catalog",
    "ah_pages",
    "ah_active",
    "ah_meta",
    "audit_logs",
    "schema_migrations",
)

_ALTER_ADD_COL_RE = re.compile(
    r"^ALTER\s+TABLE\s+([A-Za-z0-9_]+)\s+ADD\s+(?:COLUMN\s+)?([A-Za-z0-9_]+)\b",
    re.IGNORECASE,
)


def _open_conn(target: Optional[Path] = None) -> sqlite3.Connection:
    path = Path(target) if target is not None else get_db_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def ensure_schema_migrations_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            checksum TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
        """
    )


def _split_sql_statements(sql_text: str) -> List[str]:
    lines: List[str] = []
    for line in sql_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("--"):
            continue
        lines.append(line)
    cleaned = "\n".join(lines)
    return [stmt.strip() for stmt in cleaned.split(";") if stmt.strip()]


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {str(r[1]) for r in rows}


def _execute_statement_idempotently(conn: sqlite3.Connection, stmt: str) -> None:
    match = _ALTER_ADD_COL_RE.match(stmt)
    if match:
        table_name, col_name = match.group(1), match.group(2)
        if col_name in _table_columns(conn, table_name):
            return
    conn.execute(stmt)


def _ensure_legacy_columns_and_roles(conn: sqlite3.Connection) -> None:
    """兼容从任意历史阶段升级的旧库字段与角色名称。"""
    user_cols = _table_columns(conn, "users")
    if user_cols and "is_active" not in user_cols:
        conn.execute(
            "ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1"
        )
    if user_cols:
        conn.execute("UPDATE users SET role='viewer' WHERE role='user'")

    run_cols = _table_columns(conn, "forecast_runs")
    if run_cols and "status" not in run_cols:
        conn.execute(
            "ALTER TABLE forecast_runs ADD COLUMN status TEXT NOT NULL DEFAULT 'private'"
        )


def run_migrations(
    conn_or_path: Optional[Union[sqlite3.Connection, Path]] = None,
) -> List[str]:
    """按序幂等执行 backend/db/migrations/*.sql，每个版本在独立事务中提交，失败自动回滚。"""
    own_conn = not isinstance(conn_or_path, sqlite3.Connection)
    conn = (
        _open_conn(conn_or_path)
        if own_conn
        else conn_or_path  # type: ignore[assignment]
    )
    applied_now: List[str] = []
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        ensure_schema_migrations_table(conn)
        existing = {
            str(r["version"]): str(r["checksum"])
            for r in conn.execute(
                "SELECT version, checksum FROM schema_migrations"
            ).fetchall()
        }

        migration_files = sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql"))
        for sql_file in migration_files:
            version = sql_file.name.split("_", 1)[0]
            raw_bytes = sql_file.read_bytes()
            checksum = hashlib.sha256(raw_bytes).hexdigest()
            if version in existing:
                continue

            statements = _split_sql_statements(raw_bytes.decode("utf-8"))
            if conn.in_transaction:
                conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            try:
                for stmt in statements:
                    _execute_statement_idempotently(conn, stmt)
                _ensure_legacy_columns_and_roles(conn)
                conn.execute(
                    """
                    INSERT INTO schema_migrations(version, name, checksum, applied_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        version,
                        sql_file.name,
                        checksum,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
                conn.execute("COMMIT")
                applied_now.append(sql_file.name)
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

        # 即使版本已全部登记，仍幂等确保旧库兼容列完备
        _ensure_legacy_columns_and_roles(conn)
        if conn.in_transaction:
            conn.commit()
        return applied_now
    finally:
        if own_conn:
            conn.close()


def collect_table_counts(
    conn_or_path: Optional[Union[sqlite3.Connection, Path]] = None,
) -> Dict[str, int]:
    """统计数据库内各业务表的真实记录数，用于迁移前后与备份恢复核验。"""
    own_conn = not isinstance(conn_or_path, sqlite3.Connection)
    conn = (
        _open_conn(conn_or_path)
        if own_conn
        else conn_or_path  # type: ignore[assignment]
    )
    try:
        existing_tables = {
            str(r[0])
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        counts: Dict[str, int] = {}
        for tbl in CORE_TABLES:
            if tbl in existing_tables:
                counts[tbl] = int(
                    conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
                )
        return counts
    finally:
        if own_conn:
            conn.close()


def get_migration_status(
    db_path: Optional[Path] = None,
) -> Dict[str, object]:
    """查询当前数据库的 schema_migrations 版本记录与表行数摘要。"""
    with _open_conn(db_path) as conn:
        ensure_schema_migrations_table(conn)
        rows = conn.execute(
            "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version"
        ).fetchall()
        applied = [dict(r) for r in rows]
        counts = collect_table_counts(conn)
    return {
        "current_version": applied[-1]["version"] if applied else None,
        "applied_count": len(applied),
        "migrations": applied,
        "table_counts": counts,
    }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def create_backup_bundle(
    db_path: Optional[Path] = None,
    upload_dir: Optional[Path] = None,
    backup_root: Optional[Path] = None,
    label: str = "manual",
    updates_dir: Optional[Path] = None,
) -> Dict[str, object]:
    """使用 SQLite 在线备份 API 备份数据库、上传归档与版本文件，生成带 SHA256 与表计数的 manifest.json。"""
    src_db = Path(db_path) if db_path is not None else get_db_file()
    src_uploads = Path(upload_dir) if upload_dir is not None else get_upload_dir()
    src_updates = (
        Path(updates_dir)
        if updates_dir is not None
        else (ROOT / "data" / "updates")
    )
    root_dir = Path(backup_root) if backup_root is not None else DEFAULT_BACKUP_ROOT

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe_label = re.sub(r"[^A-Za-z0-9_-]", "_", label)[:24] or "backup"
    bundle_dir = root_dir / f"{stamp}_{safe_label}"
    bundle_dir.mkdir(parents=True, exist_ok=True)

    backup_db_file = bundle_dir / "system.db"
    with _open_conn(src_db) as src_conn:
        with sqlite3.connect(backup_db_file) as dst_conn:
            src_conn.backup(dst_conn)

    copied_uploads: List[Dict[str, object]] = []
    if src_uploads.is_dir():
        dst_uploads = bundle_dir / "uploads"
        for item in sorted(src_uploads.iterdir()):
            if item.is_file():
                dst_uploads.mkdir(parents=True, exist_ok=True)
                target_file = dst_uploads / item.name
                shutil.copy2(item, target_file)
                copied_uploads.append(
                    {
                        "name": item.name,
                        "size_bytes": target_file.stat().st_size,
                        "sha256": _file_sha256(target_file),
                    }
                )

    copied_updates: List[Dict[str, object]] = []
    if src_updates.is_dir():
        dst_updates = bundle_dir / "updates"
        for item in sorted(src_updates.rglob("*")):
            if item.is_file():
                rel = item.relative_to(src_updates).as_posix()
                target_file = dst_updates / rel
                target_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, target_file)
                copied_updates.append(
                    {
                        "rel_path": rel,
                        "size_bytes": target_file.stat().st_size,
                        "sha256": _file_sha256(target_file),
                    }
                )

    table_counts = collect_table_counts(backup_db_file)
    db_digest = _file_sha256(backup_db_file)
    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "label": safe_label,
        "bundle_dir": str(bundle_dir),
        "source_db": str(src_db),
        "db_file": "system.db",
        "db_sha256": db_digest,
        "db_size_bytes": backup_db_file.stat().st_size,
        "table_counts": table_counts,
        "uploads": copied_uploads,
        "updates": copied_updates,
    }
    (bundle_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def restore_backup_bundle(
    bundle_dir: Union[str, Path],
    target_db_path: Optional[Path] = None,
    target_upload_dir: Optional[Path] = None,
    target_updates_dir: Optional[Path] = None,
) -> Dict[str, object]:
    """校验备份包 SHA256 后恢复 SQLite 数据库、上传文件与版本文件，并验证恢复后记录数 100% 一致。"""
    bdir = Path(bundle_dir)
    manifest_file = bdir / "manifest.json"
    backup_db_file = bdir / "system.db"
    if not manifest_file.is_file() or not backup_db_file.is_file():
        raise FileNotFoundError(f"备份包不完整：{bdir}")

    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    actual_sha = _file_sha256(backup_db_file)
    if actual_sha != manifest.get("db_sha256"):
        raise ValueError("备份数据库 SHA256 校验失败，拒绝恢复")

    dst_db = Path(target_db_path) if target_db_path is not None else get_db_file()
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(backup_db_file) as src_conn:
        with sqlite3.connect(dst_db) as dst_conn:
            src_conn.backup(dst_conn)

    restored_uploads = 0
    if target_upload_dir is not None or manifest.get("uploads"):
        dst_uploads = (
            Path(target_upload_dir)
            if target_upload_dir is not None
            else get_upload_dir()
        )
        src_uploads = bdir / "uploads"
        if src_uploads.is_dir():
            dst_uploads.mkdir(parents=True, exist_ok=True)
            for item_meta in manifest.get("uploads", []):
                fname = item_meta["name"]
                candidate = src_uploads / fname
                if not candidate.is_file() or _file_sha256(candidate) != item_meta.get(
                    "sha256"
                ):
                    raise ValueError(f"备份上传文件 {fname} 摘要校验失败")
                shutil.copy2(candidate, dst_uploads / fname)
                restored_uploads += 1

    restored_updates = 0
    if target_updates_dir is not None or manifest.get("updates"):
        dst_updates = (
            Path(target_updates_dir)
            if target_updates_dir is not None
            else (ROOT / "data" / "updates")
        )
        src_updates = bdir / "updates"
        if src_updates.is_dir():
            for item_meta in manifest.get("updates", []):
                rel = item_meta["rel_path"]
                candidate = src_updates / rel
                if not candidate.is_file() or _file_sha256(candidate) != item_meta.get(
                    "sha256"
                ):
                    raise ValueError(f"备份版本文件 {rel} 摘要校验失败")
                out_file = dst_updates / rel
                out_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(candidate, out_file)
                restored_updates += 1

    post_counts = collect_table_counts(dst_db)
    expected_counts = manifest.get("table_counts", {})
    for tbl, cnt in expected_counts.items():
        if post_counts.get(tbl) != cnt:
            raise RuntimeError(
                f"恢复后表 {tbl} 行数不一致：预期 {cnt}，实际 {post_counts.get(tbl)}"
            )

    return {
        "restored": True,
        "target_db": str(dst_db),
        "db_sha256": _file_sha256(dst_db),
        "table_counts": post_counts,
        "restored_uploads": restored_uploads,
        "restored_updates": restored_updates,
    }
