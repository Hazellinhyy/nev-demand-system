"""普通 CSV/XLSX 的行数和质量抽检。仅处理字节与数据表，不读数据库或 HTTP 请求。"""

from __future__ import annotations

from io import BytesIO

import pandas as pd
from openpyxl import load_workbook

SAMPLE_LIMIT = 100_000

STANDARD_ALIASES = {
    "年月": {"年月", "月份", "month", "时间", "日期", "year_month"},
    "排名": {"排名", "rank", "序号"},
    "车型": {"车型", "vehicle", "vehicle_model", "车型名称", "车系"},
    "销量": {"销量", "sales", "销售量(辆)", "月销量"},
    "厂商": {"厂商", "maker", "manufacturer", "生产厂商"},
    "售价（万元）": {"售价（万元）", "售价(万元)", "price", "price_range", "指导价"},
}


def assess_sample(frame: pd.DataFrame, status: str) -> tuple[str, dict]:
    frame = frame.replace(r"^\s*$", pd.NA, regex=True)
    col_names = [str(c).strip() for c in frame.columns]
    col_lower_map = {str(c).strip().lower(): c for c in frame.columns}

    # 提取时间范围（若存在月份/日期列）
    time_range = "未包含时间列"
    for candidate in ("month", "年月", "月份", "时间", "日期", "year_month"):
        actual_col = col_lower_map.get(candidate.lower())
        if actual_col:
            time_range = "暂无日期数据"
            vals = frame[actual_col].dropna().astype(str).str.strip().loc[lambda s: s != ""]
            if not vals.empty:
                sorted_vals = sorted(vals.tolist())
                time_range = f"{sorted_vals[0]} ~ {sorted_vals[-1]}"
                break

    total_cells = int(frame.shape[0] * frame.shape[1]) if not frame.empty else 0
    missing_cells = int(frame.isna().sum().sum()) if total_cells else None
    non_null_rate = None
    if missing_cells is not None:
        non_null_rate = (total_cells - missing_cells) / total_cells * 100.0
    duplicate_rows = int(frame.duplicated().sum()) if total_cells else None

    matched_std: list[str] = []
    missing_std: list[str] = []
    lower_set = {c.lower() for c in col_names}
    for std_name, aliases in STANDARD_ALIASES.items():
        if any(a.lower() in lower_set for a in aliases):
            matched_std.append(std_name)
        else:
            missing_std.append(std_name)

    field_mapping_ready = len(missing_std) == 0
    if status == "已审核通过":
        switch_status = (
            "已通过登记审核，基础销量字段已匹配。仅供归档核验"
            if field_mapping_ready
            else "已通过登记审核，部分销量字段缺失。仅供归档核验"
        )
    elif status == "审核未通过":
        switch_status = "已驳回，禁止进入分析或建模流程"
    else:
        switch_status = "待管理员审核登记，尚未用于模型训练"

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


def _read_csv(content: bytes, encoding: str) -> tuple[pd.DataFrame, int]:
    with pd.read_csv(
        BytesIO(content), chunksize=SAMPLE_LIMIT, encoding=encoding, low_memory=False
    ) as chunks:
        first = next(chunks)
        total = len(first) + sum(len(chunk) for chunk in chunks)
    return first, total


def _excel_count(content: bytes) -> int:
    # Excel 的 max_row 可能包含只有格式的空行。与 pandas 一样保留行间空白，忽略尾部空白。
    book = load_workbook(BytesIO(content), read_only=True, data_only=True, keep_links=False)
    try:
        sheet = book.worksheets[0]
        sheet.reset_dimensions()
        last = 0
        for i, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), 1):
            if any(cell is not None and cell != "" for cell in values):
                last = i
        return last
    finally:
        book.close()


def read_sample(content: bytes, suffix: str) -> tuple[pd.DataFrame, str, int]:
    if suffix == ".csv":
        try:
            frame, total = _read_csv(content, "utf-8-sig")
            return frame, "UTF-8 / UTF-8-SIG", total
        except UnicodeDecodeError:
            frame, total = _read_csv(content, "gb18030")
            return frame, "GB18030", total
    frame = pd.read_excel(BytesIO(content), nrows=SAMPLE_LIMIT)
    total = _excel_count(content) if len(frame) == SAMPLE_LIMIT else len(frame)
    return frame, "XLSX (OOXML)", total
