from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, TypedDict, Union

from ..core.config import BACKUP_DIR, RESEARCH_DIR, UPDATES_DIR, get_db_file, get_upload_dir
from ..core.database import db_conn
from ..core.files import file_sha256

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
DEFAULT_BACKUP_ROOT: Path = BACKUP_DIR

_ALTER_ADD_COL_RE = re.compile(
    r"^ALTER\s+TABLE\s+([A-Za-z0-9_]+)\s+ADD\s+(?:COLUMN\s+)?([A-Za-z0-9_]+)\b",
    re.IGNORECASE,
)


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
    """升级早期数据库的用户和实验字段。"""
    user_cols = _table_columns(conn, "users")
    if user_cols and "is_active" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1")
    if user_cols:
        conn.execute("UPDATE users SET role='viewer' WHERE role='user'")

    run_cols = _table_columns(conn, "forecast_runs")
    if run_cols and "status" not in run_cols:
        conn.execute("ALTER TABLE forecast_runs ADD COLUMN status TEXT NOT NULL DEFAULT 'private'")


def run_migrations(
    conn_or_path: Optional[Union[sqlite3.Connection, Path]] = None,
) -> List[str]:
    """按序幂等执行 backend/db/migrations/*.sql，每个版本在独立事务中提交，失败自动回滚。"""
    if isinstance(conn_or_path, sqlite3.Connection):
        conn, own_conn = conn_or_path, False
    else:
        conn, own_conn = db_conn(conn_or_path), True
    applied_now: List[str] = []
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        ensure_schema_migrations_table(conn)
        existing = {
            str(r["version"]): str(r["checksum"])
            for r in conn.execute("SELECT version, checksum FROM schema_migrations").fetchall()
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
    if isinstance(conn_or_path, sqlite3.Connection):
        conn, own_conn = conn_or_path, False
    else:
        conn, own_conn = db_conn(conn_or_path), True
    try:
        # 包含后续新增的研究档案和实验表，表名来自 SQLite 元数据。
        counts = {}
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*' ORDER BY name"
        ).fetchall()
        for (name,) in tables:
            quoted = name.replace('"', '""')
            counts[name] = conn.execute(f'SELECT COUNT(*) FROM "{quoted}"').fetchone()[0]
        return counts
    finally:
        if own_conn:
            conn.close()


def get_migration_status(
    db_path: Optional[Path] = None,
) -> Dict[str, object]:
    """查询当前数据库的 schema_migrations 版本记录与表行数摘要。"""
    with closing(db_conn(db_path)) as conn:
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


def _inventory(directory: Path, key: str) -> list[dict]:
    """仅信任实际目录项。清单中的相对路径只用于比较，不拼入目标路径。"""
    if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
        raise ValueError(f"备份目录类型异常：{directory}")
    items = []
    if directory.is_dir():
        for path in sorted(directory.rglob("*")):
            if path.is_symlink() or not (path.is_file() or path.is_dir()):
                raise ValueError(f"备份中不支持链接或特殊文件：{path}")
            if path.is_file():
                items.append(
                    {
                        key: path.relative_to(directory).as_posix(),
                        "size_bytes": path.stat().st_size,
                        "sha256": file_sha256(path),
                    }
                )
    return items


def _task_links(conn: sqlite3.Connection) -> dict[str, int]:
    """旧版备份没有关联列。新库按实际外键核验，避免误把未关联历史算入任务。"""
    links = {}
    for table, field in (
        ("ev_runs", "parent_task_id"),
        ("ev_snapshots", "task_id"),
        ("ah_pages", "task_id"),
    ):
        if field not in _table_columns(conn, table):
            continue
        if conn.execute(f"PRAGMA foreign_key_check({table})").fetchone():
            raise ValueError(f"{table} 存在无效的任务关联")
        links[table] = conn.execute(f"SELECT COUNT({field}) FROM {table}").fetchone()[0]
    return links


def _verify_database(path: Path, manifest: dict) -> dict:
    """只读打开独立副本，核查物理完整性、表行数、数据库引用的上传文件。"""
    if path.is_symlink() or not path.is_file() or not path.stat().st_size:
        raise ValueError("备份数据库缺失、为空或为符号链接")
    if (
        file_sha256(path) != manifest["db_sha256"]
        or path.stat().st_size != manifest["db_size_bytes"]
    ):
        raise ValueError("备份数据库 SHA256 或大小校验失败")
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as conn:
        if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite 完整性校验失败")
        counts = collect_table_counts(conn)
        if not counts or counts != manifest["table_counts"]:
            raise ValueError("备份数据库表或记录数不一致")
        links = _task_links(conn)
        if "task_links" in manifest and manifest["task_links"] != links:
            raise ValueError("任务关联清单不一致")
        if (
            "schema_migrations" in counts
            and conn.execute("SELECT 1 FROM schema_migrations WHERE version='0007'").fetchone()
        ):
            if not {"users", "sessions", "audit_logs"}.issubset(counts) or not {
                "last_login_at",
                "version",
                "must_change_password",
            }.issubset(_table_columns(conn, "users")):
                raise ValueError("账号管理表或字段缺失")
            if conn.execute("PRAGMA foreign_key_check(sessions)").fetchone():
                raise ValueError("会话关联账号无效")
        if (
            "schema_migrations" in counts
            and conn.execute("SELECT 1 FROM schema_migrations WHERE version='0008'").fetchone()
        ):
            if "update_mode" not in _table_columns(conn, "ev_config"):
                raise ValueError("更新计划缺少更新模式字段")
            config = conn.execute("SELECT update_mode FROM ev_config WHERE id=1").fetchone()
            if not config or config[0] not in {"auto", "offline", "online"}:
                raise ValueError("更新计划缺失或更新模式无效")
        _verify_archived_inputs(conn, counts)
        cols = _table_columns(conn, "datasets")
        if "stored_name" in cols:
            uploads = {x["name"]: x for x in manifest["uploads"]}
            digest = "sha256" if "sha256" in cols else "NULL"
            size = "size_bytes" if "size_bytes" in cols else "NULL"
            for name, sha, n in conn.execute(f"SELECT stored_name, {digest}, {size} FROM datasets"):
                item = uploads.get(name)
                if (
                    not item
                    or (sha and sha != item["sha256"])
                    or (n is not None and n != item["size_bytes"])
                ):
                    raise ValueError(f"数据库引用的上传文件缺失或不匹配：{name}")
    return counts


def _verify_archived_inputs(conn: sqlite3.Connection, counts: dict) -> None:
    """文件摘要只能发现打包之后的损坏。再检查入库时保存的各批次和实验摘要。"""
    if counts.get("research_releases"):
        for rid, payload, digest in conn.execute("SELECT id,payload,digest FROM research_releases"):
            if (
                not isinstance(payload, str)
                or hashlib.sha256(payload.encode()).hexdigest() != digest
            ):
                raise ValueError(f"研究补证批次 #{rid} 摘要不匹配")
    if not counts.get("forecast_runs") or "config_json" not in _table_columns(
        conn, "forecast_runs"
    ):
        return
    from ..repositories.experiment_repository import load_archive

    cursor = conn.execute("SELECT * FROM forecast_runs")
    columns = [field[0] for field in cursor.description]
    for row in cursor:
        item = dict(zip(columns, row, strict=True))
        try:
            load_archive(item)
        except (ValueError, TypeError, RecursionError) as exc:
            raise ValueError(f"实验快照 #{item['id']} 配置、指标或摘要不匹配") from exc


def verify_research_files(folder: Path, inventory: Optional[list[dict]] = None) -> None:
    """核验研究清单本身和清单指向的原件，防止给残缺的源目录签发完整备份。"""
    entries = _inventory(folder, "rel_path") if inventory is None else inventory
    by_name = {item["rel_path"]: item["sha256"] for item in entries}
    if "manifest.json" not in by_name:
        raise ValueError(f"缺少教师研究资料清单：{folder / 'manifest.json'}")
    try:
        expected = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("教师研究资料清单格式错误") from exc
    if (
        not isinstance(expected, dict)
        or "supplements.json" not in expected
        or sum(name.endswith(".xlsx") for name in expected) != 5
        or any(Path(name).name != name for name in expected)
    ):
        raise ValueError("研究资料清单需包含五份教师工作簿及 supplements.json")
    if any(name not in by_name or by_name[name] != sha for name, sha in expected.items()):
        raise ValueError("教师工作簿或来源凭据缺失，或摘要与研究资料清单不一致")


def _verify_folder(folder: Path, kind: str, manifest: dict) -> None:
    key = "name" if kind == "uploads" else "rel_path"
    actual = _inventory(folder, key)
    if actual != sorted(manifest[kind], key=lambda item: Path(item[key])):
        raise ValueError(f"{kind} 附件缺失、多余或摘要不符")
    # 0005 之前的旧库可以完全没有研究资料。升级后的库必须携带完整原件。
    if kind == "research" and (actual or "research_releases" in manifest["table_counts"]):
        verify_research_files(folder, actual)


def verify_backup_bundle(bundle_dir: Union[str, Path]) -> dict:
    """兼容旧版格式。对 v2 清单本身以及每个附件做完整校验。"""
    bundle = Path(bundle_dir)
    info = bundle / "manifest.json"
    if bundle.is_symlink() or info.is_symlink() or not info.is_file():
        raise FileNotFoundError(f"备份清单缺失：{bundle}")
    manifest = json.loads(info.read_text(encoding="utf-8"))
    version = manifest.get("format_version", 1)
    if version not in (1, 2) or manifest.get("db_file") != "system.db":
        raise ValueError("未知备份格式")
    if version == 2:
        checksum = bundle / "manifest.sha256"
        if (
            checksum.is_symlink()
            or not checksum.is_file()
            or checksum.read_text().strip() != file_sha256(info)
        ):
            raise ValueError("备份清单摘要不符")
    elif (
        "research" in manifest
        or (bundle / "manifest.sha256").exists()
        or "research_releases" in manifest["table_counts"]
    ):
        raise ValueError("备份清单版本异常")
    for kind in ("uploads", "updates", "research") if version == 2 else ("uploads", "updates"):
        _verify_folder(bundle / kind, kind, manifest)
    _verify_database(bundle / "system.db", manifest)
    return manifest


def _check_separate(paths: list[Path]) -> None:
    """禁止目标包含备份本身或相互嵌套，避免整目录切换破坏库和附件。"""
    checked = []
    for path in paths:
        if path.is_symlink() or path.resolve() == Path(path.resolve().anchor):
            raise ValueError(f"不能使用链接或文件系统根目录：{path}")
        resolved = path.resolve()
        if any(resolved.is_relative_to(p) or p.is_relative_to(resolved) for p in checked):
            raise ValueError(f"备份与数据路径不能重叠：{path}")
        checked.append(resolved)


class BackupManifest(TypedDict):
    format_version: int
    created_at: str
    label: str
    bundle_dir: str
    source_db: str
    db_file: str
    db_sha256: str
    db_size_bytes: int
    table_counts: dict[str, int]
    task_links: dict[str, int]
    uploads: list[dict]
    updates: list[dict]
    research: list[dict]


class RestoreResult(TypedDict):
    restored: bool
    target_db: str
    db_sha256: str
    table_counts: dict[str, int]
    restored_uploads: int
    restored_updates: int
    restored_research: int


def create_backup_bundle(
    db_path: Optional[Path] = None,
    upload_dir: Optional[Path] = None,
    backup_root: Optional[Path] = None,
    label: str = "manual",
    updates_dir: Optional[Path] = None,
    research_dir: Optional[Path] = None,
) -> BackupManifest:
    """SQLite 一致性快照和递归附件清单。验证成功才发布整个目录。"""
    db = Path(db_path or get_db_file())
    if not db.is_file() or not db.stat().st_size:
        raise FileNotFoundError(f"源数据库不存在或为空：{db}")
    root = Path(backup_root) if backup_root is not None else DEFAULT_BACKUP_ROOT
    folders = {
        "uploads": Path(upload_dir or get_upload_dir()),
        "updates": Path(updates_dir or UPDATES_DIR),
        "research": Path(research_dir or RESEARCH_DIR),
    }
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    safe_label = re.sub(r"[^A-Za-z0-9_-]", "_", label)[:24] or "backup"
    final = root / f"{stamp}_{safe_label}"
    _check_separate([final, db, *folders.values()])
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(dir=root, prefix=".pending-"))
    try:
        snapshot = temporary / "system.db"
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(snapshot)) as target:
                source.backup(target)
                counts = collect_table_counts(target)
                links = _task_links(target)
        manifest: BackupManifest = {
            "format_version": 2,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "label": safe_label,
            "bundle_dir": str(final),
            "source_db": str(db),
            "db_file": "system.db",
            "db_sha256": file_sha256(snapshot),
            "db_size_bytes": snapshot.stat().st_size,
            "table_counts": counts,
            "task_links": links,
            "uploads": _inventory(folders["uploads"], "name"),
            "updates": _inventory(folders["updates"], "rel_path"),
            "research": _inventory(folders["research"], "rel_path"),
        }
        for kind, folder in folders.items():
            if folder.exists():
                shutil.copytree(folder, temporary / kind, symlinks=True)
        info = temporary / "manifest.json"
        info.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        (temporary / "manifest.sha256").write_text(file_sha256(info), encoding="ascii")
        verify_backup_bundle(temporary)
        os.replace(temporary, final)
        return manifest
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def restore_backup_bundle(
    bundle_dir: Union[str, Path],
    target_db_path: Optional[Path] = None,
    target_upload_dir: Optional[Path] = None,
    target_updates_dir: Optional[Path] = None,
    target_research_dir: Optional[Path] = None,
) -> RestoreResult:
    """停服恢复。先校验全部文件和各目标盘的暂存副本，最后切换库，异常逆序回滚。"""
    bundle = Path(bundle_dir)
    manifest = verify_backup_bundle(bundle)
    db = Path(target_db_path or get_db_file())
    if db.exists() and not db.is_file():
        raise ValueError("目标数据库路径类型不正确")
    if any(Path(str(db) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("目标库有 SQLite 伴随文件，请先正常关闭服务并检查数据库")
    folders = {
        "uploads": Path(
            target_upload_dir or (db.parent / "uploads" if target_db_path else get_upload_dir())
        ),
        "updates": Path(
            target_updates_dir or (db.parent / "updates" if target_db_path else UPDATES_DIR)
        ),
    }
    if "research" in manifest:
        research = Path(
            target_research_dir or (db.parent / "research" if target_db_path else RESEARCH_DIR)
        )
        _check_separate([bundle, db, *folders.values(), research])
        if research.exists() and research.is_dir() and any(research.iterdir()):
            # 随包种子为只读资料，已存在时只核验，绝不重写。
            _verify_folder(research, "research", manifest)
        else:
            folders["research"] = research
    else:
        _check_separate([bundle, db, *folders.values()])
    temporary = {}
    switched = []
    keep_for_recovery = False
    try:
        for kind, dst in [*folders.items(), ("system.db", db)]:
            dst.parent.mkdir(parents=True, exist_ok=True)
            work = Path(tempfile.mkdtemp(dir=dst.parent, prefix=".nev-restore-"))
            temporary[dst] = work
            staged = work / "new"
            if kind == "system.db":
                shutil.copy2(bundle / kind, staged)
                _verify_database(staged, manifest)
            else:
                if dst.exists() and not dst.is_dir():
                    raise ValueError(f"目标目录类型异常：{dst}")
                if (bundle / kind).is_dir():
                    shutil.copytree(bundle / kind, staged, symlinks=True)
                else:
                    staged.mkdir()
                _verify_folder(staged, kind, manifest)
        for dst, work in temporary.items():
            if dst.exists():
                os.replace(dst, work / "old")
            switched.append((dst, work))
            os.replace(work / "new", dst)
        counts = _verify_database(db, manifest)
        for kind, dst in folders.items():
            _verify_folder(dst, kind, manifest)
    except BaseException:
        try:
            for dst, work in reversed(switched):
                if dst.exists():
                    os.replace(dst, work / "failed")
                if (work / "old").exists():
                    os.replace(work / "old", dst)
        except BaseException as exc:
            keep_for_recovery = True
            raise RuntimeError(f"回滚失败，已保留临时目录：{list(temporary.values())}") from exc
        raise
    finally:
        if not keep_for_recovery:
            for work in temporary.values():
                shutil.rmtree(work, ignore_errors=True)
    return {
        "restored": True,
        "target_db": str(db),
        "db_sha256": manifest["db_sha256"],
        "table_counts": counts,
        "restored_uploads": len(manifest["uploads"]),
        "restored_updates": len(manifest["updates"]),
        "restored_research": len(manifest.get("research", [])),
    }
