from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

import pandas as pd
from fastapi import HTTPException, UploadFile

from ..core.config import MAX_UPLOAD_BYTES, SALES_FILE, SPECS_FILE, get_upload_dir
from ..core.database import db_conn
from ..repositories.dataset_repository import (
    SOURCE_CATEGORIES,
    USAGE_SCOPE_TEXT,
    ensure_dataset_columns,
    insert_dataset,
    list_datasets_rows,
)
from ..repositories.user_repository import record_audit_log


def get_datasets_list(user: dict) -> Dict[str, object]:
    items = list_datasets_rows()
    if user["role"] != "admin":
        items = [
            x
            for x in items
            if x["uploaded_by"] == user["id"] or x["status"] == "已审核通过"
        ]
    return {
        "items": items,
        "active_sources": [SALES_FILE.name, SPECS_FILE.name],
        "source_categories": SOURCE_CATEGORIES,
        "note": "上传文件先进入待审核区，仅作为归档与核验材料，不会自动覆盖当前正式分析数据源。",
    }


async def upload_dataset_file(file: UploadFile, user: dict) -> Dict[str, object]:
    name = Path(file.filename or "dataset").name
    suffix = Path(name).suffix.lower()
    if suffix not in {".csv", ".xlsx"}:
        raise HTTPException(400, "仅支持 CSV 和 XLSX 文件")
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if not content or len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(400, "文件为空或超过50MB限制")

    sha256_digest = hashlib.sha256(content).hexdigest()
    stored = (
        f"{datetime.now().strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(4)}{suffix}"
    )
    upload_dir = get_upload_dir()
    upload_dir.mkdir(parents=True, exist_ok=True)
    target = upload_dir / stored
    target.write_bytes(content)

    rows, status = None, "待校验"
    columns: List[str] = []
    try:
        if suffix == ".csv":
            try:
                frame = pd.read_csv(
                    target, nrows=100000, encoding="utf-8-sig", low_memory=False
                )
            except UnicodeDecodeError:
                frame = pd.read_csv(
                    target, nrows=100000, encoding="gb18030", low_memory=False
                )
        else:
            frame = pd.read_excel(target, nrows=100000)
        rows = int(len(frame))
        columns = [str(c) for c in frame.columns[:30]]
        status = "待审核"
    except Exception as exc:
        target.unlink(missing_ok=True)
        raise HTTPException(400, f"文件读取失败：{str(exc)[:180]}")

    uploaded_at = datetime.now(timezone.utc).isoformat()
    source_type = "上传归档"
    with db_conn() as conn:
        did = insert_dataset(
            original_name=name,
            stored_name=stored,
            file_type=suffix,
            size_bytes=len(content),
            uploaded_by=user["id"],
            uploaded_at=uploaded_at,
            row_count=rows,
            status=status,
            sha256=sha256_digest,
            source_type=source_type,
            columns=columns,
            conn=conn,
        )
        record_audit_log(
            actor_id=user["id"],
            actor_username=user["username"],
            action="dataset.upload",
            target_type="dataset",
            target_id=str(did),
            result="success",
            detail=f"上传数据集 {name} ({len(content)} bytes, {rows} 行, sha256={sha256_digest[:12]})",
            conn=conn,
        )

    return {
        "id": did,
        "filename": name,
        "original_name": name,
        "file_type": suffix,
        "size_bytes": len(content),
        "rows": rows,
        "row_count": rows,
        "columns": columns,
        "sha256": sha256_digest,
        "source_type": source_type,
        "usage_note": USAGE_SCOPE_TEXT,
        "status": status,
    }


def review_dataset_item(
    dataset_id: int, payload: dict, user: dict
) -> Dict[str, object]:
    decision = payload.get("decision") or payload.get("action")
    if decision not in {"approve", "reject"}:
        raise HTTPException(400, "decision 只能是 approve 或 reject")
    status = "已审核通过" if decision == "approve" else "审核未通过"
    reviewed_at = datetime.now(timezone.utc).isoformat()
    with db_conn() as conn:
        ensure_dataset_columns(conn)
        row = conn.execute(
            "SELECT id,original_name,source_type FROM datasets WHERE id=?",
            (dataset_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "数据集不存在")
        conn.execute(
            "UPDATE datasets SET status=?,reviewed_by=?,reviewed_at=? WHERE id=?",
            (status, user["username"], reviewed_at, dataset_id),
        )
        record_audit_log(
            actor_id=user["id"],
            actor_username=user["username"],
            action="dataset.review",
            target_type="dataset",
            target_id=str(dataset_id),
            result=status,
            detail=f"审核数据集 #{dataset_id} ({row['original_name']}) -> {status}",
            conn=conn,
        )
    return {
        "id": dataset_id,
        "status": status,
        "source_type": row["source_type"] or "上传归档",
        "note": "审核通过仅表示文件登记审核完成；当前版本仍需字段映射后才能切换为正式分析数据源。",
    }


def delete_dataset_item(dataset_id: int, user: dict) -> Dict[str, object]:
    with db_conn() as conn:
        row = conn.execute(
            "SELECT original_name,stored_name FROM datasets WHERE id=?",
            (dataset_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "数据集不存在")
        conn.execute("DELETE FROM datasets WHERE id=?", (dataset_id,))
        record_audit_log(
            actor_id=user["id"],
            actor_username=user["username"],
            action="dataset.delete",
            target_type="dataset",
            target_id=str(dataset_id),
            result="deleted",
            detail=f"删除数据集 #{dataset_id} ({row['original_name']})",
            conn=conn,
        )
    (get_upload_dir() / row["stored_name"]).unlink(missing_ok=True)
    return {"deleted": dataset_id}
