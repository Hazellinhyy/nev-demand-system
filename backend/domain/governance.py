"""读取销量核验明细，分开记录源资料取证时间和实际治理结果。"""

from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from ..collection.oweidata import FIELDS

_LOAD_ERRORS = (OSError, ValueError, KeyError, TypeError, csv.Error)
_MONTHLY = "may/五月84条逐行核验.csv"
_GROUPS = "history_check/53组核验明细.csv"
_HIGH = "high_sales/45条高值核验.csv"
_ALL = "high_sales/全部销量复核明细.csv"


def _read(root: Path, relative: str) -> list[dict]:
    try:
        with (root / relative).open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream, strict=True))
        return rows if all(None not in row and None not in row.values() for row in rows) else []
    except _LOAD_ERRORS:
        return []


def _latest(values) -> str | None:
    try:
        return max(datetime.fromisoformat(v) for v in values).isoformat()
    except _LOAD_ERRORS:
        return None


def _batch(
    key: str,
    rows: list[dict],
    issue: str,
    basis: str,
    source: str,
    unit: str = "条",
    month: str = "年月",
) -> dict:
    valid = bool(rows) and all(r.get(month) for r in rows)
    scope = "未记录"
    if valid:
        months = {str(r[month]) for r in rows}
        scope = (
            min(months)
            if len(months) == 1
            else f"{min(months)} 至 {max(months)}（{len(months)} 个月）"
        )
    return {
        "key": key,
        # 采集时间无法证明数据修正执行时间。
        "executed_at": None,
        "evidence_at": None,
        "scope": scope,
        "issue": issue,
        "basis": basis,
        "source": source,
        "unit": unit,
        "checked": len(rows) if valid else None,
        "corrected": None,
        "result": "缺少可核对的处理记录",
    }


def _monthly(root: Path) -> dict:
    rows = _read(root, _MONTHLY)
    batch = _batch(
        "may",
        rows,
        "月度榜单差异",
        "按排名逐项比对七个销量字段",
        "月度销量表与鸥维数据独立采集结果",
        month="教师原表 · 年月",
    )
    batch["cells"] = None
    if batch["checked"] is not None:
        batch["evidence_at"] = _latest(r.get("复采时间") for r in rows)
        try:
            changes = [
                sum(row[f"教师原表 · {col}"] != row[f"同排名修订表 · {col}"] for col in FIELDS)
                for row in rows
            ]
            if all(
                row["同排名修订表 · 年月"] == row["教师原表 · 年月"]
                and row["同排名修订表 · 排名"] == row["教师原表 · 排名"]
                for row in rows
            ):
                batch["corrected"] = sum(n > 0 for n in changes)
                batch["cells"] = sum(changes)
                batch["result"] = f"按原排名核对，变更 {sum(changes)} 格。"
        except KeyError:
            pass
    return batch


def _groups(root: Path) -> dict:
    rows = _read(root, _GROUPS)
    batch = _batch(
        "groups",
        rows,
        "同月多排名",
        "比对车系、厂商、编号及月销量",
        "分车型历史档案及公开榜单",
        unit="组",
    )
    if batch["checked"] is not None:
        months = {r["年月"] for r in rows}
        evidence = _read(root, "history_check/36个月取证清单.csv")
        batch["evidence_at"] = _latest(
            r.get("访问结束时间") for r in evidence if r.get("年月") in months
        )
        states = Counter(r.get("处理") for r in rows)
        if set(states) <= {"补齐车型", "编号分列"} and all(
            r.get("结果车型一") and r.get("结果车型二") for r in rows
        ):
            batch["corrected"] = states["补齐车型"]
            batch["result"] = (
                f"补齐车型 {states['补齐车型']} 组。另有 {states['编号分列']} 组按原编号分列，保留各自销量。"
            )
    return batch


def _audit_sales(root: Path) -> list[dict]:
    high, all_rows = _read(root, _HIGH), _read(root, _ALL)
    # 完整清单包括异常销量清单；两者逐行一致后，单独列出不重叠的其他记录。
    extra = (
        [r for r in all_rows if r not in high] if high and all(r in all_rows for r in high) else []
    )
    try:
        pages = json.loads((root / "high_sales/sources.json").read_text(encoding="utf8"))["pages"]
    except _LOAD_ERRORS:
        pages = {}
    result = []
    for key, rows, issue in (
        ("high", high, "异常销量核验"),
        ("audited", extra, "关联车型逐月核验"),
    ):
        batch = _batch(
            key,
            rows,
            issue,
            "按车型及月份核对销量来源，区分数值修正和无法确认的记录",
            "公开销量月表、车型榜单及行业报告",
        )
        result.append(batch)
        if batch["checked"] is None:
            continue
        refs = {code for r in rows for code in r.get("来源编号", "").split()}
        batch["evidence_at"] = _latest(pages[ref]["fetched"] for ref in refs if ref in pages)
        states = Counter(r.get("处理") for r in rows)
        if not set(states) <= {"修正", "一致", "剔除"}:
            continue
        try:
            confirmed = all(
                not r["采用销量"]
                if r["处理"] == "剔除"
                else (int(r["原销量"]) != int(r["采用销量"])) == (r["处理"] == "修正")
                for r in rows
            )
        except (ValueError, KeyError):
            confirmed = False
        if confirmed:
            batch["corrected"] = states["修正"]
            batch["result"] = (
                f"修正 {states['修正']} 条，剔除 {states['剔除']} 条，保留原值 {states['一致']} 条。"
            )
    return result


def governance_records(root: Path) -> list[dict]:
    return [_monthly(root), _groups(root), *_audit_sales(root)]
