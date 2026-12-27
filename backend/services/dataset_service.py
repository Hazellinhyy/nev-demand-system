from __future__ import annotations

import hashlib
import json
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple
from zipfile import BadZipFile

import pandas as pd
from fastapi import HTTPException

from ..core.config import (
    MAX_UPLOAD_BYTES,
    get_sales_file,
    get_specs_file,
)
from ..core.database import db_conn
from ..core.files import cached_sha256
from ..domain.dataset_inspection import assess_sample, read_sample
from ..domain.teacher_books import LABELS, inspect_template
from ..repositories.dataset_files import ArchiveError, new_file, staged_delete, verified_bytes
from ..repositories.dataset_repository import (
    SOURCE_CATEGORIES,
    USAGE_SCOPE_TEXT,
    delete_dataset,
    find_uploaded_copy,
    get_dataset,
    insert_dataset,
    list_datasets_rows,
    other_attachment_names,
    set_review_status,
)
from ..repositories.user_repository import record_audit_log
from . import market_service as market
from .auth_service import check_write_access
from .research_assets import teacher_catalog


def _safe_file_digest_and_size(path: Path) -> Tuple[str, int, str]:
    if not path.is_file():
        return "未知", 0, "未知"
    stat = path.stat()
    sha = cached_sha256(path)
    mtime_iso = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
    return sha, int(stat.st_size), mtime_iso


def build_system_assets_catalog() -> List[Dict[str, Any]]:
    """构建真实系统基线与网页采集增量资产目录。"""
    sales_path = get_sales_file()
    specs_path = get_specs_file()
    sales_sha, sales_size, sales_mtime = _safe_file_digest_and_size(sales_path)
    specs_sha, specs_size, specs_mtime = _safe_file_digest_and_size(specs_path)

    sales_ok = sales_sha == market.SALES_DIGEST
    specs_ok = specs_sha == market.SPECS_DIGEST
    extended = market.EXTENDED
    raw_df = market.get_raw_sales()
    specs_df = market.get_specs_df()
    base_start = raw_df.month.min().strftime("%Y-%m")
    base_end = raw_df.month.max().strftime("%Y-%m")
    ext_end = extended.cutoff.strftime("%Y-%m")
    added_rows = int(extended.sales.month.gt(market.BASELINE.cutoff).sum())
    approved_specs = extended.approved_specs
    spec_rev = extended.spec_revision

    return [
        {
            "asset_key": "sales_baseline",
            "name": "车型月度销量",
            "unit": "条",
            "source_type": "基准数据集",
            "file_type": sales_path.suffix.lower() or ".xlsx",
            "version": f"baseline-{base_end}",
            "updated_at": sales_mtime if sales_ok else None,
            "size_bytes": sales_size if sales_ok else None,
            "row_count": int(len(raw_df)),
            "time_range": f"{base_start} ~ {base_end} ({raw_df.month.nunique()} 个月)",
            "status": "已发布" if sales_ok else "原件变更或缺失",
            "sha256": market.SALES_DIGEST,
            "usage_scope": "市场分析与预测。原始统计口径未确认",
        },
        {
            "asset_key": "specs_baseline",
            "name": "车辆配置参数",
            "unit": "款",
            "source_type": "基准数据集",
            "file_type": specs_path.suffix.lower() or ".csv",
            "version": f"clean-{len(specs_df)}",
            "updated_at": specs_mtime if specs_ok else None,
            "size_bytes": specs_size if specs_ok else None,
            "row_count": int(len(specs_df)),
            "time_range": "按配置上市时间生效",
            "status": "已发布" if specs_ok else "原件变更或缺失",
            "sha256": market.SPECS_DIGEST,
            "usage_scope": "用于识别车系的能源类型、厂商与上市时间",
        },
        {
            "asset_key": "web_incremental_bundle",
            "name": "鸥维月度销量",
            "unit": "条",
            "source_type": "新增采集数据",
            "file_type": ".sqlite+json",
            "version": f"extended-{ext_end}",
            "updated_at": None,
            "size_bytes": None,
            "row_count": added_rows,
            "time_range": f"{extended.added_months[0]} ~ {ext_end}"
            if extended.added_months
            else "无新增销量月份",
            "status": "已发布" if added_rows else "暂无数据",
            "sha256": extended.version_digest,
            "usage_scope": "最新发布版本的月度销量补充数据",
        },
        {
            "asset_key": "active_specs",
            "name": "汽车之家在售配置",
            "unit": "款",
            "source_type": "新增采集数据",
            "file_type": ".sqlite",
            "version": spec_rev,
            "updated_at": None,
            "size_bytes": None,
            "row_count": approved_specs,
            "time_range": "按配置上市时间生效",
            "status": "已发布" if approved_specs else "暂无数据",
            "sha256": extended.spec_digest,
            "usage_scope": "用于补充在售车型的配置资料",
        },
    ]


def _usage_scope(source_type: str) -> str:
    if source_type in LABELS.values():
        return "审核通过后，可在专题研究与预测中按档案编号选择。不影响市场销量和基准研究样本"
    return USAGE_SCOPE_TEXT


def get_datasets_list(user: dict) -> Dict[str, object]:
    items = list_datasets_rows()
    for item in items:
        item["version"] = f"archive-v{item['id']}"
        item["usage_scope"] = _usage_scope(str(item["source_type"]))
    if user["role"] != "admin":
        items = [x for x in items if x["uploaded_by"] == user["id"] or x["status"] == "已审核通过"]
    return {
        "items": items,
        "system_assets": build_system_assets_catalog() + teacher_catalog(),
        "active_sources": [get_sales_file().name, get_specs_file().name],
        "source_categories": SOURCE_CATEGORIES,
        "note": "上传数据独立归档。研究资料通过审核后可在专题研究与预测中选择。",
    }


def get_dataset_detail(dataset_id: int, user: dict) -> Dict[str, Any]:
    with db_conn() as conn:
        row = get_dataset(conn, dataset_id)
    if not row:
        raise HTTPException(404, "数据集不存在")
    if (
        user["role"] != "admin"
        and row["uploaded_by"] != user["id"]
        and row["status"] != "已审核通过"
    ):
        raise HTTPException(403, "无权查看该未公开数据集详情")

    suffix = str(row["file_type"] or Path(str(row["original_name"])).suffix).lower()
    try:
        cols_meta = json.loads(row["columns_json"]) if row["columns_json"] else []
    except Exception:
        cols_meta = []

    encoding_label = "UTF-8 / UTF-8-SIG" if suffix == ".csv" else "XLSX (OOXML)"
    time_range = "未包含时间列"
    research = None
    quality_report = None
    sha_val = row["sha256"] or "未知"
    failure = ""
    rows = int(row["row_count"] or 0)
    try:
        blob = verified_bytes(row)
        if suffix not in {".xlsx", ".csv"}:
            raise ArchiveError("归档格式不受支持，请核对登记信息。")
        template = inspect_template(blob) if suffix == ".xlsx" else None
        if template or row["source_type"] in LABELS.values():
            if not template or LABELS[template["kind"]] != row["source_type"]:
                raise ArchiveError("研究资料与登记类别不符，请核对档案。")
            research = template
        else:
            frame, encoding_label, rows = read_sample(blob, suffix)
            cols_meta = [str(c) for c in frame.columns[:50]]
            time_range, quality_report = assess_sample(frame, str(row["status"]))
    except ArchiveError as exc:
        failure = str(exc)
    except (ValueError, OSError, KeyError, BadZipFile, SyntaxError, IndexError):
        failure = "无法解析归档资料，请核对原件。"
    if quality_report is None and not research:
        time_range = "未评估"
        quality_report = {
            "non_null_rate": None,
            "missing_cells": None,
            "duplicate_rows": None,
            "column_count": len(cols_meta),
            "sample_rows_checked": 0,
            "field_mapping_ready": False,
            "matched_standard_fields": [],
            "missing_standard_fields": [],
            "switch_approval_status": failure or "暂未评估数据质量",
        }
    source_type = str(row["source_type"] or "上传归档")
    if research:
        time_range = research["time_range"]
        cols_meta = research["sheets"]
        frame = pd.json_normalize(research["rows"]).map(
            lambda x: str(x) if isinstance(x, list) else x
        )
        _, quality_report = assess_sample(frame, str(row["status"]))
        quality_report.update(
            field_mapping_ready=True,
            matched_standard_fields=(
                ["销量实绩", "预测结果", "精度评价", "特征来源", "模型参数"]
                if research["kind"] == "rolling"
                else ["装车量", "市场规模", "动力结构", "平均容量"]
            ),
            missing_standard_fields=[],
            switch_approval_status="独立研究模板，审核后可手动选择",
        )
    return {
        "id": int(row["id"]),
        "original_name": str(row["original_name"]),
        "source_type": source_type,
        "file_type": suffix,
        "version": f"archive-v{row['id']}",
        "encoding": encoding_label,
        "size_bytes": int(row["size_bytes"]),
        "row_count": rows,
        "verified": not failure,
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


def upload_dataset_file(filename: str, content: bytes, user: dict) -> Dict[str, object]:
    name = Path(filename or "dataset").name
    suffix = Path(name).suffix.lower()
    if suffix not in {".csv", ".xlsx"}:
        raise HTTPException(400, "仅支持 CSV 和 XLSX 文件")
    if not content or len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(400, "文件为空或超过50MB限制")

    sha256_digest = hashlib.sha256(content).hexdigest()
    try:
        teacher = inspect_template(content) if suffix == ".xlsx" else None
    except Exception as exc:
        raise HTTPException(400, "模板校验失败，请核对数据类型、月份和统计口径") from exc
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
            frame, encoding_label, rows = read_sample(content, suffix)
            columns = [str(c) for c in frame.columns[:30]]
            time_range, _ = assess_sample(frame, "待审核")
        status = "待审核"
    except Exception as exc:
        raise HTTPException(400, "文件读取失败，请检查数据格式和编码") from exc

    uploaded_at = datetime.now(timezone.utc).isoformat()
    source_type = LABELS[teacher["kind"]] if teacher else "上传归档"
    with ExitStack() as files, db_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        check_write_access(conn, user, roles=("admin", "analyst"))
        if teacher:
            old = find_uploaded_copy(conn, user["id"], sha256_digest, source_type)
            if old:
                _check_archive(old)
                return dict(
                    id=old["id"],
                    filename=old["original_name"],
                    original_name=old["original_name"],
                    file_type=suffix,
                    size_bytes=len(content),
                    rows=rows,
                    row_count=rows,
                    columns=columns,
                    sha256=sha256_digest,
                    version=f"archive-v{old['id']}",
                    encoding=encoding_label,
                    time_range=time_range,
                    source_type=source_type,
                    usage_note="已归档，未重复写入",
                    status=old["status"],
                )
        stored = files.enter_context(new_file(content, suffix))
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


def _check_archive(row) -> None:
    try:
        verified_bytes(row)
    except ArchiveError as exc:
        raise HTTPException(409, str(exc)) from exc


def _for_update(conn, dataset_id: int, user: dict, expected: str | None):
    conn.execute("BEGIN IMMEDIATE")
    check_write_access(conn, user)
    row = get_dataset(conn, dataset_id)
    if not row:
        raise HTTPException(404, "数据集不存在")
    if expected is not None and expected != (row["reviewed_at"] or ""):
        raise HTTPException(409, "归档已由其他管理员审核，请核对最新状态后再操作。")
    return row


def review_dataset_item(dataset_id: int, payload: dict, user: dict) -> Dict[str, object]:
    decision = payload.get("decision") or payload.get("action")
    if decision not in ("approve", "reject"):
        raise HTTPException(400, "请选择通过审核或驳回")
    status = "已审核通过" if decision == "approve" else "审核未通过"
    expected = payload.get("expected_reviewed_at")
    if "expected_reviewed_at" in payload and expected is None:
        expected = ""
    detail = None
    if decision == "approve":
        # 解析放在写锁外。入锁后再次核对权限、审核时间及文件，防止检查期间被替换。
        detail = get_dataset_detail(dataset_id, user)
        if not detail["verified"]:
            raise HTTPException(409, detail["quality_report"]["switch_approval_status"])
    with db_conn() as conn:
        row = _for_update(conn, dataset_id, user, expected)
        if detail is not None:
            if (row["sha256"], row["source_type"]) != (detail["sha256"], detail["source_type"]):
                raise HTTPException(409, "档案登记信息已变更，请刷新后重试。")
            _check_archive(row)
        reviewed_at = datetime.now(timezone.utc).isoformat()
        set_review_status(conn, dataset_id, status, user["username"], reviewed_at)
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
        "note": _usage_scope(row["source_type"])
        if decision == "approve"
        else "该档案未通过审核，不能用于研究",
    }


def delete_dataset_item(
    dataset_id: int, user: dict, expected_reviewed_at: str | None = None
) -> Dict[str, object]:
    with ExitStack() as files, db_conn() as conn:
        row = _for_update(conn, dataset_id, user, expected_reviewed_at)
        try:
            names = other_attachment_names(conn, dataset_id)
            removal = files.enter_context(staged_delete(row["stored_name"], names))
        except (ArchiveError, OSError) as exc:
            raise HTTPException(409, "归档路径异常或文件被占用，未删除。请核对后重试。") from exc
        delete_dataset(conn, dataset_id)
        record_audit_log(
            actor_id=user["id"],
            actor_username=user["username"],
            action="dataset.delete",
            target_type="dataset",
            target_id=str(dataset_id),
            result="deleted",
            detail=f"删除数据集 #{dataset_id} ({row['original_name']})"
            + ("，其他档案仍在引用，保留共用附件" if removal.shared else ""),
            conn=conn,
        )
    return {"deleted": dataset_id, "cleanup_pending": removal.cleanup_pending}
