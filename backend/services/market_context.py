"""为单车回顾性对照实验对齐历史观测，不用当前配置或后续月份填补报价。"""

from __future__ import annotations

import math
import re
from decimal import Decimal

from fastapi import HTTPException

from ..domain.forecasting.validation import last_observation
from .forecast_service import capture_history
from .market_service import MarketSnapshot, filtered_sales

_AMOUNT = r"([0-9]+(?:\.[0-9]+)?)(?:\s*万元?)?"
_QUOTE = re.compile(rf"{_AMOUNT}(?:\s*[-~～–—至]\s*{_AMOUNT})?")


def _price_midpoint(value: object) -> float | None:
    """销量列单位为万元。接受单一报价或完整正区间，拒绝占位、倒序和混杂文本。"""
    match = _QUOTE.fullmatch(str(value).strip())
    if not match:
        return None
    low = Decimal(match[1])
    high = Decimal(match[2]) if match[2] else low
    if not 0 < low <= high:
        return None
    midpoint = float((low + high) / 2)
    return midpoint if math.isfinite(midpoint) and midpoint > 0 else None


def build_context(vehicle: str, energy_type: str | None, snapshot: MarketSnapshot) -> dict:
    """各列仅记录本月观测。回测时调用方须将所有列同步截到预测起点。"""
    rows, history, scope, observations = capture_history(vehicle.strip(), energy_type, snapshot)
    if scope["stale"]:
        raise HTTPException(409, scope["date_note"])
    if last_observation(history) > snapshot.cutoff:
        raise HTTPException(409, "销量月份晚于数据版本截止月，请重新核对数据版本。")

    name = str(rows.iloc[0].vehicle)
    prices = rows.set_index("month")["price_range"].reindex(history.index)
    market = filtered_sales(energy_type, snapshot)
    others = market.loc[market.month.isin(history.index) & market.vehicle.ne(name)]
    # 本车当月有真实观测。若该范围只有本车，其余车系销量与数量均为零。
    monthly = (
        others.groupby("month")
        .agg(other_sales=("sales", "sum"), competitors=("vehicle", "nunique"))
        .reindex(history.index, fill_value=0)
    )
    return {
        "vehicle": name,
        "maker": str(observations[-1]["厂商"]),
        "months": [row["月份"] for row in observations],
        "sales": [int(v) for v in history],
        "other_sales": [int(v) for v in monthly["other_sales"]],
        "competitors": [int(v) for v in monthly["competitors"]],
        "prices": [_price_midpoint(p) for p in prices],
    }
