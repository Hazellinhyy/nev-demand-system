from __future__ import annotations

import json
import sqlite3
from typing import Dict, List, Optional

from ..core.database import db_conn, inserted_id

SOURCE_CATEGORIES: Dict[str, str] = {
    "教师两阶段销量": "四车销量、回测与预测分开存储，供独立实验使用",
    "教师电池月报": "装车量、市场、动力结构、容量与来源的独立研究档案",
    "系统基线": "本地只读原始基线与扩展快照（直接驱动大盘与预测模型）",
    "网页采集": "数据更新中心自动抓取并通过双月/结构门禁的车型配置与月度销量快照",
    "上传归档": "分析师手动上传的 CSV/XLSX 归档文件（仅登记审核，未完成字段映射前不覆盖模型数据源）",
}

USAGE_SCOPE_TEXT = "上传档案仅供归档和核验，不影响市场分析和预测"


def get_dataset(conn: sqlite3.Connection, dataset_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """SELECT d.*,u.username FROM datasets d
           LEFT JOIN users u ON u.id=d.uploaded_by WHERE d.id=?""",
        (dataset_id,),
    ).fetchone()


def find_uploaded_copy(
    conn: sqlite3.Connection, user_id: int, digest: str, source_type: str
) -> sqlite3.Row | None:
    return conn.execute(
        """SELECT * FROM datasets WHERE uploaded_by=? AND sha256=? AND source_type=?
           ORDER BY id LIMIT 1""",
        (user_id, digest, source_type),
    ).fetchone()


def set_review_status(
    conn: sqlite3.Connection, dataset_id: int, status: str, reviewer: str, reviewed_at: str
) -> None:
    conn.execute(
        "UPDATE datasets SET status=?,reviewed_by=?,reviewed_at=? WHERE id=?",
        (status, reviewer, reviewed_at, dataset_id),
    )


def delete_dataset(conn: sqlite3.Connection, dataset_id: int) -> None:
    conn.execute("DELETE FROM datasets WHERE id=?", (dataset_id,))


def other_attachment_names(conn: sqlite3.Connection, dataset_id: int) -> list[str]:
    """在删除登记的同一写事务内核对所有上传者的引用，旧库不保证存储名唯一。"""
    return [
        row[0]
        for row in conn.execute(
            "SELECT DISTINCT stored_name FROM datasets WHERE id<>?", (dataset_id,)
        )
    ]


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
    return inserted_id(cur)


def list_datasets_rows() -> List[Dict[str, object]]:
    with db_conn() as conn:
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
