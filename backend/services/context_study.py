"""只读、按固定市场快照运行的销量代理对照试验，不进入正式报告选模。"""

from __future__ import annotations

import pandas as pd
from fastapi import HTTPException

from ..domain.forecasting.context import evaluate
from . import market_service
from .charging import charging_summary
from .factor_sources import attach_factors, factor_book
from .market_context import build_context

TARGET = "样本车系月销量（辆），作为市场需求的代理观测"
LIMIT = "当前快照的回顾性检验。历史榜单及动力归类可能事后修订，无法据此估计未满足需求。"


def compare_context(
    samples: dict, horizon: int, energy_type: str | None, snapshot: market_service.MarketSnapshot
) -> dict:
    first_increment = market_service.BASELINE.cutoff + pd.offsets.MonthBegin(1)
    price_break = first_increment.strftime("%Y-%m")
    result = evaluate(
        **{
            key: samples[key] for key in ("months", "sales", "other_sales", "competitors", "prices")
        },
        horizon=horizon,
        price_break=price_break,
    )
    cutoff = snapshot.cutoff
    future = pd.date_range(cutoff + pd.offsets.MonthBegin(1), periods=horizon, freq="MS")
    return {
        **result,
        "vehicle": samples["vehicle"],
        "maker": samples["maker"],
        "energy_type": energy_type or "全部能源类型",
        "history_months": len(samples["months"]),
        "as_of": cutoff.strftime("%Y-%m"),
        "forecast_labels": future.strftime("%Y-%m").tolist() if result["available"] else [],
        "version_key": snapshot.version_key,
        "version_digest": snapshot.version_digest,
        "target": TARGET,
        "limitation": LIMIT,
        "inputs": {k: v for k, v in samples.items() if k not in {"vehicle", "maker"}},
        "price_break": price_break,
    }


def with_publications(study: dict) -> dict:
    """同一次读取同时支撑月报证据和按发布日期对齐的增量回测。"""
    items = charging_summary()["items"]
    book, metadata = factor_book(study["as_of"], items)
    origins = [w["train_end"] for w in study["windows"]] + [study["as_of"]]
    return {
        **study,
        "factors": attach_factors(study, book, metadata),
        "charging_at_origin": {
            month: next((item for item in reversed(items) if item["published"][:7] <= month), None)
            for month in origins
        },
    }


def run_context_study(
    vehicle: str, energy_type: str | None, horizon: int, version_digest: str
) -> dict:
    snapshot = market_service.current_snapshot()
    if version_digest != snapshot.version_digest:
        raise HTTPException(409, "市场数据已更新，请刷新历史销量后重试。")
    samples = build_context(vehicle, energy_type, snapshot)
    return with_publications(compare_context(samples, horizon, energy_type, snapshot))
