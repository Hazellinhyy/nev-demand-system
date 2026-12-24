from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pandas as pd
from fastapi import HTTPException, UploadFile

from ..audit import BASEHASH
from ..core.config import (
    MAX_UPLOAD_BYTES,
    SALES_FILE,
    SPECS_FILE,
    get_sales_file,
    get_specs_file,
    get_upload_dir,
)
from ..core.database import db_conn
from ..domain.teacher_books import LABELS, inspect_template
from .research_assets import teacher_catalog
from ..repositories.dataset_repository import (
    SOURCE_CATEGORIES,
    USAGE_SCOPE_TEXT,
    ensure_dataset_columns,
    insert_dataset,
    list_datasets_rows,
)
from ..repositories.user_repository import record_audit_log
from .market_service import (
    get_approved_spec_count,
    get_extended_sales,
    get_raw_sales,
    get_spec_rev,
    get_specs_df,
)

STANDARD_SALES_FIELDS = ["年月", "排名", "车型", "销量", "厂商", "售价（万元）", "车型ID"]
STANDARD_ALIASES = {
    "年月": {"年月", "month", "时间", "日期", "year_month"},
    "排名": {"排名", "rank", "序号"},
    "车型": {"车型", "vehicle", "vehicle_model", "车型名称", "车系"},
    "销量": {"销量", "sales", "销售量(辆)", "月销量"},
    "厂商": {"厂商", "maker", "manufacturer", "生产厂商"},
    "售价（万元）": {"售价（万元）", "售价(万元)", "price", "price_range", "指导价"},
}


@lru_cache(maxsize=4)
def _cached_file_sha256(path_str: str, mtime_ns: int) -> str:
    return hashlib.sha256(Path(path_str).read_bytes()).hexdigest()


def _safe_file_digest_and_size(path: Path) -> Tuple[str, int, str]:
    if not path.is_file():
        return "未知", 0, "未知"
    stat = path.stat()
    sha = _cached_file_sha256(str(path), stat.st_mtime_ns)
    mtime_iso = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
    return sha, int(stat.st_size), mtime_iso


def build_system_assets_catalog() -> List[Dict[str, Any]]:
    """构建真实系统基线与网页采集增量资产目录。"""
    sales_path = get_sales_file()
    specs_path = get_specs_file()
    sales_sha, sales_size, sales_mtime = _safe_file_digest_and_size(sales_path)
    specs_sha, specs_size, specs_mtime = _safe_file_digest_and_size(specs_path)

    raw_df = get_raw_sales()
    ext_df = get_extended_sales()
    specs_df = get_specs_df()
    base_start = raw_df.month.min().strftime("%Y-%m")
    base_end = raw_df.month.max().strftime("%Y-%m")
    ext_end = ext_df.month.max().strftime("%Y-%m")
    added_rows = max(0, int(len(ext_df) - len(raw_df)))
    approved_specs = get_approved_spec_count()
    spec_rev = get_spec_rev() or "baseline"

    return [
        {
            "asset_key": "sales_baseline",
            "name": sales_path.name,
            "source_type": "系统基线",
            "file_type": sales_path.suffix.lower() or ".xlsx",
            "version": f"baseline-{base_end}",
            "updated_at": sales_mtime,
            "size_bytes": sales_size,
            "row_count": int(len(raw_df)),
            "time_range": f"{base_start} ~ {base_end} (137 个月)",
            "status": "正式基线数据源（只读保护）",
            "sha256": sales_sha if sales_sha != "未知" else BASEHASH,
            "usage_scope": "直接驱动 baseline 与 extended 版本的历史月度销量序列",
        },
        {
            "asset_key": "specs_baseline",
            "name": specs_path.name,
            "source_type": "系统基线",
            "file_type": specs_path.suffix.lower() or ".csv",
            "version": "clean-9851",
            "updated_at": specs_mtime,
            "size_bytes": specs_size,
            "row_count": int(len(specs_df)),
            "time_range": "覆盖至 2026-05 上市车系参数",
            "status": "正式参数主表（只读保护）",
            "sha256": specs_sha,
            "usage_scope": "提供车型能源类型、厂商与上市时间线基线证据",
        },
        {
            "asset_key": "web_incremental_bundle",
            "name": f"鸥维月度增量 ({added_rows} 行) + 汽车之家在售增量 ({approved_specs} 款)",
            "source_type": "网页采集",
            "file_type": ".sqlite+json",
            "version": f"extended-{ext_end} · spec-{spec_rev}",
            "updated_at": sales_mtime,
            "size_bytes": 0,
            "row_count": int(added_rows + approved_specs),
            "time_range": f"2026-06 ~ {ext_end}" if ext_end > base_end else base_end,
            "status": "自动校验入库（与基线物理隔离）",
            "sha256": spec_rev,
            "usage_scope": "仅在 X-NEV-Version: extended 下与基线动态合并参与分析与预测",
        },
    ]


def _inspect_dataframe_Frame(
    frame: pd.DataFrame, status: str
) -> Tuple[str, Dict[str, Any]]:
    col_names = [str(c).strip() for c in frame.columns]
    col_lower_map = {c.lower(): c for c in col_names}

    # 提取时间范围（若存在月份/日期列）
    time_range = "未包含时间列"
    for candidate in ("month", "年月", "时间", "日期", "year_month"):
        actual_col = col_lower_map.get(candidate.lower())
        if actual_col and not frame.empty:
            vals = (
                frame[actual_col]
                .dropna()
                .astype(str)
                .str.strip()
                .loc[lambda s: s != ""]
            )
            if not vals.empty:
                sorted_vals = sorted(vals.tolist())
                time_range = f"{sorted_vals[0]} ~ {sorted_vals[-1]}"
                break

    total_cells = int(frame.shape[0] * frame.shape[1]) if not frame.empty else 0
    missing_cells = int(frame.isna().sum().sum()) if not frame.empty else 0
    non_null_rate = (
        round((total_cells - missing_cells) / total_cells * 100.0, 2)
        if total_cells > 0
        else 100.0
    )
    duplicate_rows = int(frame.duplicated().sum()) if not frame.empty else 0

    matched_std: List[str] = []
    missing_std: List[str] = []
    lower_set = {c.lower() for c in col_names}
    for std_name, aliases in STANDARD_ALIASES.items():
        if any(a.lower() in lower_set for a in aliases):
            matched_std.append(std_name)
        else:
            missing_std.append(std_name)

    field_mapping_ready = len(missing_std) == 0
    if status == "已审核通过":
        switch_status = (
            "已通过文件登记审核；字段可映射，仍需管理员执行正式数据源切换审批（当前未覆盖基线）"
            if field_mapping_ready
            else "已通过文件登记审核；缺少标准销量字段，仅作归档参考，不可切换为建模源"
        )
    elif status == "审核未通过":
        switch_status = "已驳回，禁止进入分析或建模流程"
    else:
        switch_status = "待管理员审核登记（未进入训练集，不覆盖系统基线）"

    report = {
        "non_null_rate": non_null_rate,
        "missing_cells": missing_cells,
        "duplicate_rows": duplicate_rows,
        "column_count": int(len(col_names)),
        "sample_rows_checked": int(len(frame)),
        "field_mapping_ready": field_mapping_ready,
        "matched_standard_fields": matched_std,
        "missing_standard_fields": missing_std,
        "switch_approval_status": switch_status,
    }
    return time_range, report


def _read_stored_dataset_frame(
    target: Path, suffix: str
) -> Tuple[pd.DataFrame, str]:
    if suffix == ".csv":
        try:
            df = pd.read_csv(
                target, nrows=100000, encoding="utf-8-sig", low_memory=False
            )
            return df, "UTF-8 / UTF-8-SIG"
        except UnicodeDecodeError:
            df = pd.read_csv(
                target, nrows=100000, encoding="gb18030", low_memory=False
            )
            return df, "GB18030"
    df = pd.read_excel(target, nrows=100000)
    return df, "XLSX (OOXML Binary)"


def _usage_scope(source_type: str) -> str:
    if source_type in LABELS.values():
        return "审核通过后可在研究页按文件摘要单独选择，不覆盖正式销量和教师原件"
    return USAGE_SCOPE_TEXT


def get_datasets_list(user: dict) -> Dict[str, object]:
    items = list_datasets_rows()
    for item in items:
        item["version"] = f"archive-v{item['id']}"
        item["usage_scope"] = _usage_scope(item["source_type"])
    if user["role"] != "admin":
        items = [
            x
            for x in items
            if x["uploaded_by"] == user["id"] or x["status"] == "已审核通过"
        ]
    return {
        "items": items,
        "system_assets": build_system_assets_catalog() + teacher_catalog(),
        "active_sources": [SALES_FILE.name, SPECS_FILE.name],
        "source_categories": SOURCE_CATEGORIES,
        "note": "普通上传文件只用于归档与核验。教师模板审核通过后可在研究页选择，不覆盖正式销量。",
    }


def get_dataset_detail(dataset_id: int, user: dict) -> Dict[str, Any]:
    with db_conn() as conn:
        ensure_dataset_columns(conn)
        row = conn.execute(
            """
            SELECT d.id,d.original_name,d.stored_name,d.file_type,d.size_bytes,
                   d.uploaded_at,d.row_count,d.status,d.uploaded_by,d.sha256,
                   d.source_type,d.columns_json,d.reviewed_by,d.reviewed_at,u.username
            FROM datasets d
            LEFT JOIN users u ON u.id=d.uploaded_by
            WHERE d.id=?
            """,
            (dataset_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "数据集不存在")
    if (
        user["role"] != "admin"
        and row["uploaded_by"] != user["id"]
        and row["status"] != "已审核通过"
    ):
        raise HTTPException(403, "无权查看该未公开数据集详情")

    stored_path = get_upload_dir() / str(row["stored_name"])
    suffix = str(row["file_type"] or Path(str(row["original_name"])).suffix).lower()
    try:
        cols_meta = (
            json.loads(row["columns_json"]) if row["columns_json"] else []
        )
    except Exception:
        cols_meta = []

    encoding_label = "UTF-8 / UTF-8-SIG" if suffix == ".csv" else "XLSX (OOXML)"
    time_range = "未包含时间列"
    research = None
    if stored_path.is_file():
        try:
            if row["source_type"] in LABELS.values():
                research = inspect_template(stored_path.read_bytes())
            else:
                frame, encoding_label = _read_stored_dataset_frame(stored_path, suffix)
                cols_meta = [str(c) for c in frame.columns[:50]]
                time_range, quality_report = _inspect_dataframe_Frame(frame, str(row["status"]))
            sha_val = (
                row["sha256"]
                or hashlib.sha256(stored_path.read_bytes()).hexdigest()
            )
        except Exception:
            sha_val = row["sha256"] or "未知"
            quality_report = {
                "non_null_rate": 100.0,
                "missing_cells": 0,
                "duplicate_rows": 0,
                "column_count": len(cols_meta),
                "sample_rows_checked": int(row["row_count"] or 0),
                "field_mapping_ready": False,
                "matched_standard_fields": [],
                "missing_standard_fields": STANDARD_SALES_FIELDS[:6],
                "switch_approval_status": "归档文件读取受限，不可切换为正式分析源",
            }
    else:
        sha_val = row["sha256"] or "未知"
        empty_df = pd.DataFrame(columns=cols_meta)
        _, quality_report = _inspect_dataframe_Frame(
            empty_df, str(row["status"])
        )
        quality_report["sample_rows_checked"] = int(row["row_count"] or 0)

    source_type = str(row["source_type"] or "上传归档")
    if research:
        if research["sha256"] != sha_val:
            raise HTTPException(409, "归档内容和登记摘要不符")
        time_range = research["time_range"]
        cols_meta = research["sheets"]
        frame = pd.json_normalize(research["rows"]).map(lambda x: str(x) if isinstance(x,list) else x)
        _, quality_report = _inspect_dataframe_Frame(frame, str(row["status"]))
        quality_report.update(field_mapping_ready=True, matched_standard_fields=cols_meta,
                              missing_standard_fields=[], switch_approval_status="独立研究模板，审核后可手动选择")
    elif source_type in LABELS.values():
        raise HTTPException(409, "教师归档无法复核，请检查原件")
    return {
        "id": int(row["id"]),
        "original_name": str(row["original_name"]),
        "source_type": source_type,
        "file_type": suffix,
        "version": f"archive-v{row['id']}",
        "encoding": encoding_label,
        "size_bytes": int(row["size_bytes"]),
        "row_count": int(row["row_count"] or 0),
        "time_range": time_range,
        "uploaded_at": str(row["uploaded_at"]),
        "uploader": str(row["username"] or f"uid:{row['uploaded_by']}"),
        "status": str(row["status"]),
        "sha256": str(sha_val),
        "columns": cols_meta,
        "source_description": SOURCE_CATEGORIES.get(source_type, USAGE_SCOPE_TEXT),
        "usage_scope": _usage_scope(source_type),
        "reviewed_by": row["reviewed_by"],
        "reviewed_at": row["reviewed_at"],
        "quality_report": quality_report,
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
    try:
        teacher = inspect_template(content) if suffix == ".xlsx" else None
    except Exception as exc:
        raise HTTPException(400, f"模板校验失败：{str(exc)[:160]}") from exc
    stored = (
        f"{datetime.now().strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(4)}{suffix}"
    )
    upload_dir = get_upload_dir()
    upload_dir.mkdir(parents=True, exist_ok=True)
    target = upload_dir / stored
    target.write_bytes(content)

    rows, status = None, "待校验"
    columns: List[str] = []
    encoding_label = "UTF-8"
    time_range = "未包含时间列"
    try:
        if teacher:
            encoding_label = "XLSX (OOXML)"
            rows = len(teacher["rows"])
            columns = teacher["sheets"]
            time_range = teacher["time_range"]
        else:
            frame, encoding_label = _read_stored_dataset_frame(target, suffix)
            rows = int(len(frame))
            columns = [str(c) for c in frame.columns[:30]]
            time_range, _ = _inspect_dataframe_Frame(frame, "待审核")
        status = "待审核"
    except Exception as exc:
        target.unlink(missing_ok=True)
        raise HTTPException(400, f"文件读取失败：{str(exc)[:180]}")

    uploaded_at = datetime.now(timezone.utc).isoformat()
    source_type = LABELS[teacher["kind"]] if teacher else "上传归档"
    with db_conn() as conn:
        if teacher:
            conn.execute("BEGIN IMMEDIATE")
            old = conn.execute(
                "SELECT * FROM datasets WHERE uploaded_by=? AND sha256=? AND source_type=? ORDER BY id LIMIT 1",
                (user["id"], sha256_digest, source_type),
            ).fetchone()
            if old:
                target.unlink(missing_ok=True)
                return dict(id=old["id"],filename=old["original_name"],original_name=old["original_name"],
                            file_type=suffix,size_bytes=len(content),rows=rows,row_count=rows,columns=columns,
                            sha256=sha256_digest,version=f"archive-v{old['id']}",encoding=encoding_label,
                            time_range=time_range,source_type=source_type,usage_note="已归档，未重复写入",status=old["status"])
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
        "version": f"archive-v{did}",
        "encoding": encoding_label,
        "time_range": time_range,
        "source_type": source_type,
        "usage_note": _usage_scope(source_type),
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
