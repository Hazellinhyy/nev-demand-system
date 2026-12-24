from __future__ import annotations

import csv
from collections import Counter
from functools import lru_cache
from typing import Dict, List

import pandas as pd
from fastapi import HTTPException

from ..collection.oweidata import FIELDS, now
from ..core.config import ROOT
from ..core.database import db_conn
from ..core.version_context import is_extended_version
from ..domain.sales_quality import (
    CORE_FIELDS,
    REASONS,
    energy_flags,
    energy_text,
    field_gaps,
    percent,
)
from ..domain.teacher_schema import key
from ..repositories.snapshot_repository import quality_counts
from ..schemas.market import IssueKind
from . import market_service as market


def _checklist(relative: str) -> list[dict]:
    with (ROOT / "evidence" / relative).open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream, strict=True))
    if not rows or any(None in row or None in row.values() for row in rows):
        raise ValueError(f"核验清单为空或列数不符 {relative}")
    return rows


def _history_counts() -> dict:
    counts = {
        "may_checked_rows": None,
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
        counts["may_checked_rows"] = len(may)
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
def _published_changes(
    baseline: market.MarketSnapshot, extended: market.MarketSnapshot
) -> dict[str, int]:
    return _changes(baseline.sales, extended.sales)


def _version_diff(
    baseline: market.MarketSnapshot, extended: market.MarketSnapshot, issues: int
) -> dict:
    raw, current = baseline.sales, extended.sales
    diff = _published_changes(baseline, extended)
    added, deleted = diff["added_rows"], diff["deleted_rows"]
    months = list(extended.added_months)
    return {
        "baseline_cutoff": baseline.cutoff.strftime("%Y-%m") if len(raw) else None,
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
            f"扩展版使用在售配置 {extended.approved_specs:,} 款。"
        ),
    }


def _query_validation() -> tuple[dict, bool]:
    """有效库保留早期页已收录的配置，后续问题页未必对应同一批次。"""
    with db_conn() as conn:
        isolated_sales, isolated_pages, issues, active, failed = quality_counts(conn)
    total = active + issues
    return {
        "isolated_sales_snapshots": isolated_sales,
        "isolated_spec_pages": isolated_pages,
        "active_spec_count": active,
        "issue_spec_count": issues,
        "evaluated_spec_count": total,
        "pass_rate": percent(active, total),
        "scope": "当前库有效配置和各车系最新已核验页问题配置的汇总。两者可能跨批次或重叠，比例仅供库内核对，无法据此判断单批通过率。",
    }, bool(failed)


def _counts(flags: pd.DataFrame) -> dict:
    totals = flags[["matched", "unmatched", "pending", "unknown", "nev"]].sum()
    counts = flags.reason.value_counts()
    return {
        "total_rows": len(flags),
        **{f"{key}_rows": int(value) for key, value in totals.items()},
        "unclassified_rows": len(flags) - int(totals.matched),
        "match_rate": percent(int(totals.matched), len(flags)),
        "reasons": [
            {"code": code, "label": REASONS[code], "rows": int(n)} for code, n in counts.items()
        ],
    }


def _coverage(sales: pd.DataFrame, flags: pd.DataFrame) -> dict:
    monthly = [
        {"month": month.strftime("%Y-%m"), **_counts(group)}
        for month, group in flags.groupby(sales.month)
    ]
    months = set(sales.month)
    missing = (
        [
            month.strftime("%Y-%m")
            for month in pd.date_range(sales.month.min(), sales.month.max(), freq="MS")
            if month not in months
        ]
        if months
        else []
    )
    affected = (
        sales.loc[~flags.matched]
        .groupby(["vehicle", "maker"])
        .size()
        .sort_values(ascending=False, kind="stable")
        .head(5)
    )
    return {
        **_counts(flags),
        "monthly": monthly,
        "missing_months": missing,
        "top_vehicles": [
            {"vehicle": vehicle, "maker": maker, "rows": int(n)}
            for (vehicle, maker), n in affected.items()
            if n > 1
        ],
    }


@lru_cache(maxsize=2)
def _diagnose(snapshot: market.MarketSnapshot) -> tuple[dict, dict, int, pd.DataFrame]:
    # 只缓存两个只读发布视图。明细按需分页，不在汇总里返回单条记录。
    sales = snapshot.sales.reset_index(drop=True)
    flags = energy_flags(sales.energy_type)
    flags["reason"] = snapshot.reasons or [None] * len(sales)
    flags.loc[flags.unknown, "reason"] = "unknown"
    flags.loc[flags.pending, "reason"] = "multiple"
    flags.loc[flags.unmatched & flags.reason.isna(), "reason"] = "unspecified"
    coverage = _coverage(sales, flags)
    gaps = field_gaps(sales)
    missing = int(gaps.sum().sum())
    flags["missing"] = gaps.any(axis=1)
    fields = {
        "total_cells": int(gaps.size),
        "missing_cells": missing,
        "nonempty_cells": int(gaps.size) - missing,
        "missing_rows": int(flags.missing.sum()),
        "missing_by_field": gaps.sum().to_dict(),
        "completeness_rate": percent(int(gaps.size) - missing, int(gaps.size)),
        "placeholder_maker_rows": int(sales.maker.fillna("").str.strip().eq("未知厂商").sum()),
    }
    keys = [sales.month, sales.maker.map(key), sales.vehicle.map(market.clean_name)]
    flags["group_id"] = sales.groupby(keys, sort=False, dropna=False).ngroup()
    flags["multi_rank"] = flags.group_id.duplicated(keep=False)
    multi = int(flags.loc[flags.multi_rank, "group_id"].nunique())
    flags["unclassified"] = ~flags.matched
    flags["month"] = sales.month.dt.strftime("%Y-%m")
    flags["vehicle_id"] = sales.vehicle_id.map(market.vehicle_code)
    flags["maker"] = sales.maker.fillna("").astype(str)
    flags["vehicle"] = sales.vehicle.fillna("").astype(str)
    flags["rank"] = sales["rank"]
    flags.sort_values(
        ["month", "maker", "vehicle", "rank", "vehicle_id"], kind="stable", inplace=True
    )
    return coverage, fields, multi, flags


def _issue_row(sales: pd.DataFrame, row) -> dict:
    source = sales.iloc[row.Index]
    energy = source.energy_type
    evidence = source.get("energy_note")
    return {
        "month": row.month,
        "maker": row.maker,
        "vehicle": row.vehicle,
        "vehicle_id": row.vehicle_id or None,
        "rank": None if pd.isna(row.rank) else int(row.rank),
        "sales": None if pd.isna(source.sales) else int(source.sales),
        "energy_type": "" if pd.isna(energy) else str(energy).strip(),
        "included_in_nev": row.nev,
        "reason_code": row.reason,
        "reason": REASONS.get(row.reason, "有明确能源依据"),
        "evidence": "" if pd.isna(evidence) else str(evidence)[:250],
        "missing_fields": [
            name for name in CORE_FIELDS if pd.isna(source[name]) or not str(source[name]).strip()
        ],
    }


def get_quality_issues(
    version_digest: str,
    kind: IssueKind,
    month: str | None,
    maker: str,
    q: str,
    page: int,
    page_size: int,
) -> dict:
    snapshot = market.current_snapshot()
    if version_digest != snapshot.version_digest:
        raise HTTPException(409, "数据版本已变化，请刷新质量摘要后重新查看记录")
    flags = _diagnose(snapshot)[3]
    rows = flags[flags[kind]]
    if month:
        rows = rows[rows.month.eq(month)]
    if maker:
        rows = rows[rows.maker.eq(maker)]
    if q:
        found = [
            rows[field].str.contains(q, case=False, regex=False)
            for field in ("vehicle", "maker", "vehicle_id")
        ]
        rows = rows[found[0] | found[1] | found[2]]
    if kind == "multi_rank":
        rows = rows.drop_duplicates("group_id")
    start = (page - 1) * page_size
    part = rows.iloc[start : start + page_size]
    members = {}
    if kind == "multi_rank":
        # 命中一个编号也要能查看同一组的其他成员。
        for row in flags[flags.group_id.isin(part.group_id)].itertuples():
            members.setdefault(row.group_id, []).append(_issue_row(snapshot.sales, row))
    return {
        "version_key": snapshot.version_key,
        "version_digest": snapshot.version_digest,
        "kind": kind,
        "month": month,
        "maker": maker,
        "q": q,
        "page": page,
        "page_size": page_size,
        "total": len(rows),
        "items": [
            {**_issue_row(snapshot.sales, row), "members": members.get(row.group_id, [])}
            for row in part.itertuples()
        ],
    }


def get_data_quality() -> dict:
    baseline, extended = market.BASELINE, market.EXTENDED
    snapshot = extended if is_extended_version() else baseline
    sales_df = snapshot.sales
    specs_df = market.get_specs_df()
    sales_rows = int(len(sales_df))
    sales_months = int(sales_df.month.nunique())
    sales_start = sales_df.month.min().strftime("%Y-%m") if sales_rows else None
    sales_end = sales_df.month.max().strftime("%Y-%m") if sales_rows else None
    sales_vehicles = int(sales_df.vehicle.nunique())
    sales_makers = int(sales_df.maker.nunique())
    spec_rows = len(specs_df) + snapshot.approved_specs

    coverage, fields, multi_rank_groups, _ = _diagnose(snapshot)
    live, failed = _query_validation()
    version_diff = _version_diff(baseline, extended, live["issue_spec_count"])
    history = {
        "applicable": market.is_using_teacher(),
        "may_checked_rows": version_diff.pop("may_checked_rows"),
    }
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
            "field_source": "同一月份、规范车系名及规范厂商名",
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
        "read_at": now(),
        "last_update_at": snapshot.updated_at,
        "last_update_failed": failed,
        "coverage": coverage,
        "field_quality": fields,
        "ingestion": {
            "stages": list(snapshot.imports),
            "unavailable": [] if snapshot.imports else ["该批次未记录导入前统计"],
        },
        "history": history,
        "live_validation": live,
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
        "energy_matched_rows": coverage["matched_rows"],
        "multi_rank_groups": multi_rank_groups,
        "energy_match_rate": coverage["match_rate"],
        "energy_types": energy_text(sales_df.energy_type)
        .replace("", "未注明")
        .value_counts()
        .to_dict(),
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
        "energy_matched_ratio": coverage["match_rate"],
        "duplicate_keys": multi_rank_groups,
        "completeness_rate": fields["completeness_rate"],
        "missing_cells": fields["missing_cells"],
        "energy_unmatched_rows": coverage["unmatched_rows"],
        "pending_verify_rows": coverage["pending_rows"],
        "energy_unknown_rows": coverage["unknown_rows"],
        "identity_conflict_count": live["issue_spec_count"],
        "isolated_snapshot_count": live["isolated_sales_snapshots"] + live["isolated_spec_pages"],
        "spec_validation_pass_rate": live["pass_rate"],
        "version_diff": version_diff,
        "provenance": provenance,
        "metric_definitions": metric_definitions,
    }
