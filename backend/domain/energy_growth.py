"""在同一筛选范围内按自然月比较动力结构和销量增长。"""

from __future__ import annotations

import re
from typing import Literal

import pandas as pd

from .market_metrics import energy_totals


def _totals(rows: pd.DataFrame) -> dict[str, int]:
    if rows.empty:
        return {}
    # 分类列可能还保留未在这个月出现的标签，不能让分组把它们计为零。
    if isinstance(rows.energy_type.dtype, pd.CategoricalDtype):
        rows = rows.assign(energy_type=rows.energy_type.astype(object))
    groups = energy_totals(rows)
    return {label: int(sales) for label, sales in zip(groups.energy_type, groups.sales)}


def _percent(value: int | None, total: int | None) -> float | None:
    if value is None or not total:
        return None
    return round(100 * value / total, 6)


def _change(sales: int | None, base_sales: int | None) -> dict:
    delta = sales - base_sales if sales is not None and base_sales is not None else None
    return {
        "sales": sales,
        "base_sales": base_sales,
        "delta": delta,
        "growth_pct": _percent(delta, base_sales),
    }


def energy_growth(frame: pd.DataFrame, month: str, comparison: Literal["yoy", "mom"]) -> dict:
    """只使用传入的样本。缺期、缺类保留空值，有记录的零销量参与差额计算。"""
    if not re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", month):
        raise ValueError("月份格式应为 YYYY-MM")
    if comparison not in ("yoy", "mom"):
        raise ValueError("比较方式应为 yoy 或 mom")
    current_month = pd.Period(month, freq="M")
    if not isinstance(current_month, pd.Period):
        raise ValueError("月份不能为空")
    base_month = current_month - (12 if comparison == "yoy" else 1)
    current: dict[str, int] = {}
    base: dict[str, int] = {}
    if not frame.empty:
        periods = frame.month.dt.to_period("M")
        current = _totals(frame.loc[periods.eq(current_month)])
        base = _totals(frame.loc[periods.eq(base_month)])
    total = sum(current.values()) if current else None
    base_total = sum(base.values()) if base else None

    items = []
    # 保留 energy_totals 的销量降序和并列顺序，再附上仅在基期出现的类别。
    for label in current | base:
        sales, previous = current.get(label), base.get(label)
        change = _change(sales, previous)
        share_change = None
        if sales is not None and previous is not None and total and base_total:
            # 两个份额先通分相减，最后才舍入到百分点。
            share_change = _percent(sales * base_total - previous * total, total * base_total)
        items.append(
            {
                "energy_type": label,
                **change,
                "share_pct": _percent(sales, total),
                "base_share_pct": _percent(previous, base_total),
                "share_change_pp": share_change,
                "contribution_pp": _percent(change["delta"], base_total),
            }
        )
    return {
        "month": month,
        "base_month": str(base_month),
        "comparison": comparison,
        **_change(total, base_total),
        "items": items,
    }


def matched_growth(frame: pd.DataFrame, result: dict) -> dict | None:
    """只比较两期都能唯一识别、厂商及动力标签均未变化的车系。"""
    if frame.empty or result["sales"] is None or result["base_sales"] is None:
        return None
    periods = frame.month.dt.to_period("M")
    selected = periods.isin([pd.Period(result[key], freq="M") for key in ("month", "base_month")])
    rows = frame.loc[selected].assign(period=periods[selected])
    if rows.period.nunique() != 2:
        return None

    # 在排除歧义前标记同月重复的全部记录，避免只剩其中一行时误认身份唯一。
    duplicate = rows.duplicated(["period", "vehicle"], keep=False)
    unique = rows.loc[~duplicate & ~rows.ambiguous]
    # 每个名称每月最多一行，重复的厂商与车系组合恰好是跨月配对，无需逐车查询。
    identity = ["maker", "vehicle"]
    paired = unique.loc[unique.duplicated(identity, keep=False)]
    stable = paired.loc[paired.duplicated([*identity, "energy_type"], keep=False)]
    return {
        "count": len(stable) // 2,
        "changed_count": (len(paired) - len(stable)) // 2,
        "breakdown": energy_growth(stable, result["month"], result["comparison"]),
    }
