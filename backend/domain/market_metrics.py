"""月度销量、同环比与全榜名次。只接收同一市场范围内的记录。"""

from __future__ import annotations

from typing import Optional

import pandas as pd

from .teacher_schema import EMPTY

VEHICLE_KEYS = ["vehicle", "maker", "energy_type", "code"]


def _ratio(current: Optional[float], previous: Optional[float]) -> Optional[float]:
    if current is None or previous is None or previous == 0:
        return None
    return round(100 * (current - previous) / abs(previous), 2)


def energy_totals(frame: pd.DataFrame) -> pd.DataFrame:
    """两处能源构成采用一致的销量、车系去重及并列排序口径。"""
    groups = frame.groupby("energy_type", as_index=False).agg(
        sales=("sales", "sum"), vehicles=("vehicle", "nunique")
    )
    if not isinstance(groups, pd.DataFrame):
        raise ValueError("能源汇总缺少销量或车系列")
    return groups.sort_values("sales", ascending=False, kind="stable")


def monthly_sales(d: pd.DataFrame) -> pd.DataFrame:
    return d.groupby("month", sort=True)["sales"].sum().reset_index()


def month_changes(m: pd.DataFrame) -> tuple[list[Optional[float]], list[Optional[float]]]:
    """只在上一自然月、去年同月确实存在时计算，缺月不按零处理。"""
    stamps, values = m.month.tolist(), m.sales.astype(float).tolist()
    index = {stamp: i for i, stamp in enumerate(stamps)}
    mom, yoy = [], []
    for stamp, value in zip(stamps, values):
        previous = index.get(stamp - pd.DateOffset(months=1))
        same = index.get(stamp - pd.DateOffset(months=12))
        mom.append(_ratio(value, values[previous]) if previous is not None else None)
        yoy.append(_ratio(value, values[same]) if same is not None else None)
    return mom, yoy


def valid_prices(frame: pd.DataFrame) -> pd.Series:
    """只认销量行的报价，不拿目录现价回填历史缺口。"""
    text = frame.price_range.astype("string").fillna("").str.strip()
    return text.mask(text.isin(EMPTY) | text.str.fullmatch(r"0+(?:\.0+)?(?:\s*-\s*0+(?:\.0+)?)?"))


def ranked_rows(frame: pd.DataFrame, dim: str, unknown_brand: str) -> list[dict]:
    """在检索、排序与分页前统一计算份额和名次。"""
    if frame.empty:
        return []
    keys = VEHICLE_KEYS if dim == "vehicle" else [dim]
    price_of = {}
    ambiguous = set()
    if dim == "vehicle":
        ambiguous = set(frame.loc[frame.ambiguous, "vehicle"])
    # 按身份和月份排序聚合，使每组的 last 对应最后一次观测。
    monthly = frame.groupby(keys + ["month"], sort=True)["sales"].sum().reset_index()
    grouped = monthly.groupby(keys, as_index=False).agg(
        sales=("sales", "sum"),
        months=("month", "nunique"),
        last_observation=("month", "max"),
        last_observed_sales=("sales", "last"),
    )
    if not isinstance(grouped, pd.DataFrame):
        raise ValueError("榜单分组结果缺少必要的统计列")
    if dim != "vehicle":
        grouped["vehicles"] = grouped[dim].map(frame.groupby(dim).vehicle.nunique())
    else:
        priced = (
            frame.assign(price=valid_prices(frame)).dropna(subset=["price"]).sort_values("month")
        )
        price_of = priced.groupby(keys).price.last().to_dict()
    # 累计和最后观测仍使用全部月份，仅末月、环比与同比需要逐对象查表。
    reference = monthly.month.max()
    last = reference.year * 12 + reference.month
    periods = monthly.month.dt.year * 12 + monthly.month.dt.month
    needed = periods.isin([last, last - 1, last - 12])
    lookup = {
        (*key, int(month)): int(sales)
        for key, month, sales in zip(
            monthly.loc[needed, keys].itertuples(index=False, name=None),
            periods[needed],
            monthly.sales[needed],
        )
    }
    total = int(frame.sales.sum())
    # groupby 默认按键排列，稳定排序使同销量时的先后顺序与详情页一致。
    # 先确定全榜名次，再按关键词筛选。未识别品牌是未归属销量的集合，不是品牌。
    grouped = grouped.sort_values("sales", ascending=False, kind="stable")
    reference_label = reference.strftime("%Y-%m")
    items = []
    rank = 0
    for row in grouped.to_dict("records"):
        row_name = row[dim]
        unassigned = dim == "brand" and row_name == unknown_brand
        if not unassigned:
            rank += 1
        identity = [row[key] for key in keys]
        # 所有对象在同一末月比较。停销车型保留最后的真实观测，不能混入当期榜单。
        latest = lookup.get((*identity, last))
        previous = lookup.get((*identity, last - 1))
        same = lookup.get((*identity, last - 12))
        item = {
            "rank": None if unassigned else rank,
            "name": row_name,
            "sales": int(row["sales"]),
            "share": round(100 * row["sales"] / total, 2) if total else None,
            "months": int(row["months"]),
            "latest_month": reference_label,
            "latest_sales": latest,
            "last_observation": row["last_observation"].strftime("%Y-%m"),
            "last_observed_sales": int(row["last_observed_sales"]),
            "mom": _ratio(latest, previous),
            "yoy": _ratio(latest, same),
        }
        if dim != "vehicle":
            item["vehicles"] = int(row["vehicles"])
        else:
            item.update(
                maker=row["maker"],
                energy_type=row["energy_type"],
                vehicle_id=row["code"] or None,
                ambiguous=row["vehicle"] in ambiguous,
                price_range=price_of.get(tuple(identity)),
            )
        items.append(item)
    return items
