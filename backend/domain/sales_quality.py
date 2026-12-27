"""销量发布与质量诊断共享的计数口径。所有派生列保存在建模输入之外。"""

from datetime import date, timedelta

import pandas as pd

from .energy_types import KNOWN_ENERGY, NEV_TYPES

CORE_FIELDS = ["month", "rank", "vehicle", "sales", "maker", "price_range"]
SALES_COLUMNS = [*CORE_FIELDS, "vehicle_id"]
REASONS = {
    "early": "记录月份早于已有证据",
    "no_evidence": "缺少车系、厂商或时间依据",
    "multiple": "存在多种动力，需核验",
    "unknown": "未注明或未知类别",
    "unspecified": "原因未细分",
}


def percent(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator * 100, 2) if denominator else None


def energy_text(values: pd.Series) -> pd.Series:
    return values.fillna("").astype(str).str.strip()


def energy_flags(values: pd.Series) -> pd.DataFrame:
    energy = energy_text(values)
    flags = pd.DataFrame(
        {
            "matched": energy.isin(KNOWN_ENERGY),
            "unmatched": energy.eq("未匹配"),
            "pending": energy.eq("多种能源/待核验"),
        }
    )
    flags["unknown"] = ~(flags["matched"] | flags["unmatched"] | flags["pending"])
    flags["nev"] = energy.isin(NEV_TYPES)
    return flags


def field_gaps(frame: pd.DataFrame) -> pd.DataFrame:
    return frame.loc[:, CORE_FIELDS].replace(r"^\s*$", pd.NA, regex=True).isna()


def parse_sales(frame: pd.DataFrame) -> pd.DataFrame:
    return frame.assign(
        month=pd.to_datetime(frame["month"].astype(str), format="%Y-%m", errors="coerce"),
        sales=pd.to_numeric(frame["sales"], errors="coerce"),
        rank=pd.to_numeric(frame["rank"], errors="coerce"),
    )


def import_stage(
    name: str,
    source: str,
    raw: pd.DataFrame,
    output_rows: int,
    *,
    parsed: pd.DataFrame | None = None,
    maker_filled_rows: int = 0,
) -> dict:
    """按入口分别核对。失败原因可重叠，实际剔除量只计一次。"""
    missing = field_gaps(raw)
    if parsed is None:
        parsed = parse_sales(raw)
    return {
        "name": name,
        "source": source,
        "input_rows": len(raw),
        "output_rows": output_rows,
        "dropped_rows": len(raw) - output_rows,
        "missing_by_field": missing.sum().to_dict(),
        "invalid_month_rows": int(parsed.month.isna().sum()),
        "invalid_sales_rows": int(parsed.sales.isna().sum()),
        "invalid_vehicle_rows": int(missing.vehicle.sum()),
        "maker_filled_rows": maker_filled_rows,
    }


def coverage_counts(flags: pd.DataFrame, sales: pd.Series) -> dict:
    """按销量记录计数，并按同一批已识别记录计算销量加权占比。"""
    totals = flags[["matched", "unmatched", "pending", "unknown", "nev"]].sum()
    total_sales = int(sales.sum())
    matched_sales = int(sales[flags.matched].sum())
    return {
        "total_rows": len(flags),
        **{f"{name}_rows": int(value) for name, value in totals.items()},
        "unclassified_rows": len(flags) - int(totals.matched),
        "match_rate": percent(int(totals.matched), len(flags)),
        "matched_sales": matched_sales,
        "total_sales": total_sales,
        "weighted_rate": percent(matched_sales, total_sales),
    }


def raw_fields(stages: tuple[dict, ...]) -> dict | None:
    if not stages:
        return None
    total = sum(stage["input_rows"] for stage in stages) * len(CORE_FIELDS)
    missing = sum(sum(stage["missing_by_field"].values()) for stage in stages)
    return dict(
        total_cells=total,
        missing_cells=missing,
        nonempty_cells=total - missing,
        completeness_rate=percent(total - missing, total),
    )


def _ordinal(month: pd.Series) -> pd.Series:
    return month.dt.year * 12 + month.dt.month


def series_signals(sales: pd.DataFrame, ambiguous: set[str]) -> pd.DataFrame:
    """只对身份唯一的时间序列诊断相邻月份。断点计在缺月后的首个真实观测上。"""
    ordered = sales.loc[~sales.vehicle.isin(ambiguous), ["vehicle", "month", "sales"]].sort_values(
        ["vehicle", "month"]
    )
    previous = ordered.groupby("vehicle", sort=False)[["month", "sales"]].shift()
    distance = _ordinal(ordered.month) - _ordinal(previous.month)
    change = (ordered.sales - previous.sales).abs()
    large = distance.eq(1) & previous.sales.gt(0) & change.ge(100) & change.ge(previous.sales)
    return pd.DataFrame(
        {
            "previous_month": previous.month,
            "previous_sales": previous.sales,
            "gap": distance.gt(1),
            "volatility": large,
        }
    )


def forecast_eligibility(nev: pd.DataFrame, ambiguous: set[str], cutoff: pd.Timestamp) -> dict:
    """按新能源筛选后再判断身份。仅复核样本长度和时点，不执行拟合。"""
    ordered = nev.loc[~nev.vehicle.isin(ambiguous), ["vehicle", "month"]].sort_values(
        ["vehicle", "month"]
    )
    # 每次变更车系或跨越缺失月份，重新计算连续长度，与末段连续序列截取规则一致。
    step = _ordinal(ordered.month).groupby(ordered.vehicle, sort=False).diff()
    ordered["length"] = ordered.groupby(step.ne(1).cumsum(), sort=False).cumcount() + 1
    last = ordered.drop_duplicates("vehicle", keep="last")
    stale = last.month.lt(cutoff)
    short = last.length.lt(8)
    # 统一比较切分保留 3 到 12 个测试月，训练集至少 18 个月，过期样本只回测。
    test_months = (last.length // 5).clip(3, 12)
    compare = (last.length - test_months).ge(18)
    return {
        "nev_series": int(nev.vehicle.nunique()),
        "ambiguous_series": len(ambiguous),
        "unique_series": len(last),
        "short_series": int(short.sum()),
        "stale_series": int((~short & stale).sum()),
        "forecast_series": int((~short & ~stale).sum()),
        "compare_series": int(compare.sum()),
        "backtest_only_series": int((compare & stale).sum()),
    }


ANOMALIES = {
    "unmatched": (
        "缺少能源依据",
        "车系、厂商或月份缺少有效配置依据。",
        "保留总销量，排除在新能源样本之外。",
    ),
    "pending": (
        "多种动力待核验",
        "同一车系有多种动力，无法分拆当月各动力销量。",
        "无法将整条记录归入新能源。",
    ),
    "unknown": (
        "未知能源类别",
        "能源标签为空、未注明或缺少可核对的分类。",
        "不计入能源识别和新能源样本。",
    ),
    "missing": (
        "核心字段缺失",
        "六个核心字段中至少一项为空，按记录去重。",
        "需按缺失字段判断影响，缺报价不影响销量序列。",
    ),
    "volatility": (
        "销量异常波动",
        "身份唯一，前月销量大于零，连续两月相差至少 100 辆且变幅不低于 100%。",
        "波动可能影响拟合，仅提示核对，不自动修正。",
    ),
    "gap": (
        "车系销量缺月",
        "身份唯一，前后两次观测间有缺月，计入缺口后的首条记录。",
        "预测仅采用最近一段连续月份，缺月不补零。",
    ),
    "ambiguous": (
        "车系身份歧义",
        "全量记录中同名车系有不同厂商、多个有效编号或同月多条记录。",
        "按选定能源重新判断，身份仍有歧义时不能建模。",
    ),
    "multi_rank": (
        "同月多排名",
        "同月、同厂商、同一规范车系名有多条记录。",
        "不同编号可能代表不同车型，需核对归属，不直接去重。",
    ),
}


def anomaly_counts(flags: pd.DataFrame, multi: int) -> list[dict]:
    return [
        {
            "kind": kind,
            "label": label,
            "rule": rule,
            "impact": impact,
            "rows": int(flags[kind].sum()),
            "sales": int(flags.loc[flags[kind], "sales"].sum()),
            "groups": multi if kind == "multi_rank" else None,
        }
        for kind, (label, rule, impact) in ANOMALIES.items()
    ]


def issue_description(kind: str, row) -> str:
    if kind == "gap":
        first = row.previous_month + pd.offsets.MonthBegin(1)
        last = date.fromisoformat(row.month + "-01") - timedelta(days=1)
        return f"{first:%Y-%m} 至 {last:%Y-%m} 缺少观测。此处销量为恢复观测后的首月销量。"
    if kind == "volatility":
        change = row.sales - row.previous_sales
        return f"{row.previous_month:%Y-%m} 销量 {int(row.previous_sales):,} 辆，本月较上月变化 {int(change):+,} 辆（{change / row.previous_sales:+.2%}）。"
    if kind in {"unmatched", "unclassified", "unknown", "pending"}:
        return REASONS[row.reason]
    return ANOMALIES[kind][1]
