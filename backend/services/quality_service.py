from __future__ import annotations

import csv
from collections import Counter
from functools import lru_cache
from typing import Any, Dict, List

import pandas as pd

from ..collection.oweidata import FIELDS
from ..core.config import ROOT
from ..core.database import db_conn
from ..core.version_context import is_extended_version
from ..domain.teacher_schema import key
from ..repositories.snapshot_repository import quality_counts
from . import market_service as market


def _checklist(relative: str) -> list[dict]:
    with (ROOT / "evidence" / relative).open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream, strict=True))
    if not rows or any(None in row or None in row.values() for row in rows):
        raise ValueError(f"核验清单为空或列数不符 {relative}")
    return rows


def _history_counts() -> dict:
    counts = {
        "may_2026_reconciled_cells": None,
        "may_2026_reconciled_rows": None,
        "history_53_groups_reconciled": None,
        "high_45_outliers_reconciled": None,
    }
    if not market.is_using_teacher():
        return {**counts, "historical_scope": "当前工作簿不适用教师原件的固定核验清单。"}
    scope = ["教师原件和随包网页增量的固定核验清单，独立于实时行数变动。"]
    try:
        may = _checklist("may/五月84条逐行核验.csv")
        changes = [
            sum(row[f"教师原表 · {col}"] != row[f"同排名修订表 · {col}"] for col in FIELDS)
            for row in may
        ]
        counts["may_2026_reconciled_rows"] = sum(n > 0 for n in changes)
        counts["may_2026_reconciled_cells"] = sum(changes)
        scope.append(
            f"2026-05 按原排名核对 {len(may)} 条差异记录，逐列比较教师表与修订表七个字段。"
        )
    except (OSError, ValueError, KeyError, csv.Error):
        scope.append("五月差异清单不可用。")
    for field, name, path in [
        (
            "history_53_groups_reconciled",
            "多排名核验（含网页增量）",
            "history_check/53组核验明细.csv",
        ),
        (
            "high_45_outliers_reconciled",
            "首批高值核验（不含延伸复核）",
            "high_sales/45条高值核验.csv",
        ),
    ]:
        try:
            rows = _checklist(path)
            months = {row["年月"] for row in rows}
            counts[field] = len(rows)
            scope.append(f"{name}覆盖 {min(months)} 至 {max(months)} 的 {len(months)} 个月。")
        except (OSError, ValueError, KeyError, csv.Error):
            scope.append(f"{name}清单不可用。")
    return {**counts, "historical_scope": "".join(scope)}


def _row_counts(frame: pd.DataFrame) -> Counter:
    # 按实际出现次数配对。缺号键可重复，但不会替代任何一个已知编号。
    rows = Counter()
    for row in frame.itertuples(index=False):
        code = market.vehicle_code(row.vehicle_id)
        identity = (row.month, key(row.maker), market.clean_name(row.vehicle), code)
        price = "" if pd.isna(row.price_range) else str(row.price_range).strip()
        rank = None if pd.isna(row.rank) else row.rank
        sales = None if pd.isna(row.sales) else row.sales
        rows[identity, (sales, price), rank] += 1
    return rows


def _changes(before: pd.DataFrame, after: pd.DataFrame) -> dict[str, int]:
    original = _row_counts(before)
    current = _row_counts(after)

    # 先消去完全相同的出现次数，再忽略排名、最后忽略内容，只保留业务键。
    def without_last(counts):
        grouped = Counter()
        for fields, n in counts.items():
            grouped[fields[:-1]] += n
        return grouped

    old = without_last(original - current)
    new = without_last(current - original)
    rank_only = (old & new).total()
    removed = without_last(old - new)
    inserted = without_last(new - old)
    return {
        "rank_changed_rows": rank_only,
        "revised_rows": (removed & inserted).total(),
        "deleted_rows": (removed - inserted).total(),
        "added_rows": (inserted - removed).total(),
    }


@lru_cache(maxsize=1)
def _published_changes(extended: market.MarketSnapshot) -> dict[str, int]:
    return _changes(market.get_raw_sales(), extended.sales)


def _version_diff(extended: market.MarketSnapshot, issues: int) -> dict:
    raw, current = market.get_raw_sales(), extended.sales
    diff = _published_changes(extended)
    added, deleted = diff["added_rows"], diff["deleted_rows"]
    months = list(extended.added_months)
    return {
        "baseline_cutoff": market.BASELINE.cutoff.strftime("%Y-%m") if len(raw) else None,
        "extended_cutoff": extended.cutoff.strftime("%Y-%m") if len(current) else None,
        "baseline_rows": len(raw),
        "extended_rows": len(current),
        "baseline_specs": len(market.get_specs_df()),
        **diff,
        "added_months": months,
        **_history_counts(),
        "approved_incremental_specs": extended.approved_specs,
        "isolated_incremental_specs": issues,
        "spec_revision": extended.spec_revision,
        "summary": (
            f"按年月、厂商、规范车系和可用编号核对，新增 {added:,} 条，减少 {deleted:,} 条。"
            f"销量或报价修订 {diff['revised_rows']:,} 条，仅排名变化 {diff['rank_changed_rows']:,} 条。"
            f"新增月份为 {', '.join(months) if months else '无'}。"
            f"扩展版使用在售配置 {extended.approved_specs:,} 款，数据库最新已核验页隔离 {issues:,} 款。"
        ),
    }


def _query_isolation_and_conflict_stats() -> Dict[str, Any]:
    """从 SQLite 快照表与参数表读取真实的异常隔离与身份冲突统计。"""
    with db_conn() as conn:
        (
            isolated_sales_snapshots,
            isolated_spec_pages,
            spec_issue_count,
            active_spec_count,
        ) = quality_counts(conn)

    total_evaluated = active_spec_count + spec_issue_count
    pass_rate = (
        round(active_spec_count / total_evaluated * 100.0, 2) if total_evaluated > 0 else None
    )
    return {
        "isolated_sales_snapshots": isolated_sales_snapshots,
        "isolated_spec_pages": isolated_spec_pages,
        "isolated_snapshot_count": isolated_sales_snapshots + isolated_spec_pages,
        "identity_conflict_count": spec_issue_count,
        "active_spec_count": active_spec_count,
        "spec_validation_pass_rate": pass_rate,
    }


def get_data_quality() -> dict:
    extended = market.EXTENDED
    snapshot = extended if is_extended_version() else market.BASELINE
    sales_df = snapshot.sales
    specs_df = market.get_specs_df()
    sales_rows = int(len(sales_df))
    sales_months = int(sales_df.month.nunique())
    sales_start = sales_df.month.min().strftime("%Y-%m") if sales_rows else None
    sales_end = sales_df.month.max().strftime("%Y-%m") if sales_rows else None
    sales_vehicles = int(sales_df.vehicle.nunique())
    sales_makers = int(sales_df.maker.nunique())
    spec_rows = len(specs_df) + snapshot.approved_specs

    core = sales_df[["month", "rank", "vehicle", "sales", "maker", "price_range"]]
    missing_cells = int(core.replace(r"^\s*$", pd.NA, regex=True).isna().sum().sum())
    completeness_rate = (
        round((core.size - missing_cells) / core.size * 100.0, 2) if core.size else None
    )

    energy = sales_df.energy_type.fillna("").astype(str).str.strip()
    matched = energy.isin(market.KNOWN_ENERGY)
    energy_matched_rows = int(matched.sum())
    energy_unmatched_rows = int((energy == "未匹配").sum())
    pending_verify_rows = int((energy == "多种能源/待核验").sum())
    unknown = sales_rows - energy_matched_rows - energy_unmatched_rows - pending_verify_rows
    multi_rank_groups = int((sales_df.groupby(["vehicle", "maker", "month"]).size() > 1).sum())
    energy_match_rate = round(float(matched.mean() * 100), 2) if sales_rows else None
    iso_stats = _query_isolation_and_conflict_stats()
    version_diff = _version_diff(extended, iso_stats["identity_conflict_count"])
    provenance = {
        "active_version": snapshot.version_key,
        "data_label": snapshot.label,
        "cutoff_month": sales_end,
        **snapshot.metadata(),
        "sales_source_file": market.SALES_PATH.name,
        "sales_source_sha256": market.SALES_DIGEST,
        "specs_source_file": market.SPECS_PATH.name,
        "specs_source_sha256": market.SPECS_DIGEST,
        "added_months": list(snapshot.added_months),
    }
    metric_definitions: List[Dict[str, str]] = [
        {
            "metric": "核心字段非空完整率 (completeness_rate)",
            "field_source": "sales_df[month, rank, vehicle, sales, maker, price_range]",
            "formula": "(总单元格数 - 空值/空白单元格数) / 总单元格数 × 100%",
        },
        {
            "metric": "能源依据匹配率 (energy_match_rate)",
            "field_source": "sales_df.energy_type (关联 autohome_vehicle_specs.csv + 能源证据.csv + ah_active)",
            "formula": "已识别能源类型行数 / 销量总行数 × 100%，未匹配、待核验、空值和未知类别不计入分子",
        },
        {
            "metric": "同月多排名组数 (multi_rank_groups)",
            "field_source": "sales_df.groupby([vehicle, maker, month])",
            "formula": "同月、同厂商、同一分析车系名出现超过一次的组数",
        },
        {
            "metric": "在售配置身份冲突/缺项隔离数 (identity_conflict_count)",
            "field_source": "SQLite ah_pages.issue & ah_active",
            "formula": "按车系取最新已核验页，合计身份冲突、重复或指导价缺失等问题配置数",
        },
        {
            "metric": "在售配置校验通过率 (spec_validation_pass_rate)",
            "field_source": "SQLite ah_active / (ah_active + ah_pages.issue)",
            "formula": "数据库有效配置数 / (有效配置数 + 各车系最新已核验页问题数) × 100%，无样本时不计算",
        },
    ]

    return {
        "sales_rows": sales_rows,
        "sales_months": sales_months,
        "sales_start": sales_start,
        "sales_end": sales_end,
        "sales_vehicles": sales_vehicles,
        "sales_makers": sales_makers,
        "spec_rows": spec_rows,
        "spec_columns_loaded": len(
            specs_df.columns.difference(["base_name", "price_numeric", "range_numeric"])
        ),
        "energy_matched_rows": energy_matched_rows,
        "multi_rank_groups": multi_rank_groups,
        "energy_match_rate": energy_match_rate,
        "energy_types": energy.replace("", "未注明").value_counts().to_dict(),
        "warnings": [
            "同时核对车系、厂商和月份。缺少上市时间时可依据历史存档月判定动力，未匹配记录不推断。",
            "按车型取最近连续月份建模，缺月不补零。新能源计数限于参数表可归类的样本。",
            "油电并存的车系单列待核验。历史同销量缺项已按月核对，同月同厂商的不同编号分列。排名为清洗后的顺序。",
        ],
        # 保留已有 API 字段
        "month_range": [sales_start, sales_end],
        "month_count": sales_months,
        "unique_vehicles": sales_vehicles,
        "unique_makers": sales_makers,
        "energy_matched_ratio": energy_match_rate,
        "duplicate_keys": multi_rank_groups,
        "completeness_rate": completeness_rate,
        "missing_cells": missing_cells,
        "energy_unmatched_rows": energy_unmatched_rows,
        "pending_verify_rows": pending_verify_rows,
        "energy_unknown_rows": unknown,
        "identity_conflict_count": iso_stats["identity_conflict_count"],
        "isolated_snapshot_count": iso_stats["isolated_snapshot_count"],
        "spec_validation_pass_rate": iso_stats["spec_validation_pass_rate"],
        "version_diff": version_diff,
        "provenance": provenance,
        "metric_definitions": metric_definitions,
    }
