from __future__ import annotations

import json
import sqlite3
from typing import Dict, List, Optional

from ..core.database import db_conn

SOURCE_CATEGORIES: Dict[str, str] = {
    "教师两阶段销量": "四车销量、回测与预测分开存储，供独立实验使用",
    "教师电池月报": "装车量、市场、动力结构、容量与来源的独立研究档案",
    "系统基线": "本地只读原始基线与扩展快照（直接驱动大盘与预测模型）",
    "网页采集": "数据更新中心自动抓取并通过双月/结构门禁的车型配置与月度销量快照",
    "上传归档": "分析师手动上传的 CSV/XLSX 归档文件（仅登记审核，未完成字段映射前不覆盖模型数据源）",
}

USAGE_SCOPE_TEXT = "上传归档待字段映射，不自动覆盖系统基线分析数据源"


def ensure_dataset_columns(conn: sqlite3.Connection) -> None:
    """幂等确保 datasets 表包含 sha256、source_type、columns_json、reviewed_by、reviewed_at 字段。"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(datasets)").fetchall()}
    if "sha256" not in cols:
        conn.execute("ALTER TABLE datasets ADD COLUMN sha256 TEXT")
    if "source_type" not in cols:
        conn.execute(
            "ALTER TABLE datasets ADD COLUMN source_type TEXT NOT NULL DEFAULT '上传归档'"
        )
    if "columns_json" not in cols:
        conn.execute("ALTER TABLE datasets ADD COLUMN columns_json TEXT")
    if "reviewed_by" not in cols:
        conn.execute("ALTER TABLE datasets ADD COLUMN reviewed_by TEXT")
    if "reviewed_at" not in cols:
        conn.execute("ALTER TABLE datasets ADD COLUMN reviewed_at TEXT")


def insert_dataset(
    original_name: str,
    stored_name: str,
    file_type: str,
    size_bytes: int,
    uploaded_by: int,
    uploaded_at: str,
    row_count: Optional[int],
    status: str,
    sha256: str,
    source_type: str,
    columns: List[str],
    conn: sqlite3.Connection,
) -> int:
    ensure_dataset_columns(conn)
    cur = conn.execute(
        """
        INSERT INTO datasets(
            original_name,stored_name,file_type,size_bytes,uploaded_by,uploaded_at,
            row_count,status,sha256,source_type,columns_json
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            original_name,
            stored_name,
            file_type,
            size_bytes,
            uploaded_by,
            uploaded_at,
            row_count,
            status,
            sha256,
            source_type,
            json.dumps(columns, ensure_ascii=False),
        ),
    )
    return int(cur.lastrowid)


def list_datasets_rows() -> List[Dict[str, object]]:
    with db_conn() as conn:
        ensure_dataset_columns(conn)
        rows = conn.execute(
            """
            SELECT d.id,d.original_name,d.file_type,d.size_bytes,d.uploaded_at,
                   d.row_count,d.status,d.uploaded_by,d.sha256,d.source_type,
                   d.columns_json,d.reviewed_by,d.reviewed_at,u.username
            FROM datasets d
            LEFT JOIN users u ON u.id=d.uploaded_by
            ORDER BY d.id DESC
            """
        ).fetchall()
    items: List[Dict[str, object]] = []
    for r in rows:
        item = dict(r)
        raw_cols = item.pop("columns_json", None)
        try:
            cols = json.loads(raw_cols) if raw_cols else []
        except Exception:
            cols = []
        item["columns"] = cols if isinstance(cols, list) else []
        item["uploader"] = item.get("username") or f"uid:{item.get('uploaded_by')}"
        item["source_type"] = item.get("source_type") or "上传归档"
        item["usage_scope"] = USAGE_SCOPE_TEXT
        items.append(item)
    return items
