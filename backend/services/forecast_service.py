from __future__ import annotations

import sys
from typing import Optional

import pandas as pd
from fastapi import HTTPException

from ..audit import BASEHASH
from ..domain.forecasting import (
    compute_time_scope,
    extract_last_contiguous_series,
    fit_forecast as _domain_fit_forecast,
)
from .market_service import (
    data_label,
    filtered_sales,
    get_spec_rev,
    month_text,
    query_name,
    view,
)


def _resolve_fit_forecast():
    main_mod = sys.modules.get("backend.main")
    if main_mod is not None and hasattr(main_mod, "fit_forecast"):
        return getattr(main_mod, "fit_forecast")
    return _domain_fit_forecast


def _series_for_vehicle(vehicle: str, energy_type: Optional[str]) -> pd.Series:
    d = filtered_sales(energy_type)
    d = d[d.vehicle.eq(query_name(vehicle))]
    if d.empty:
        raise HTTPException(
            404, "没有找到该车型在当前能源类型筛选下的销量记录"
        )
    return extract_last_contiguous_series(d)


def observation_log(vehicle: str, energy_type: Optional[str], series: pd.Series) -> list[dict]:
    d = filtered_sales(energy_type)
    d = d[
        d.vehicle.eq(query_name(vehicle)) & d.month.isin(series.index)
    ].sort_values(["month", "rank"])
    return [
        {
            "月份": r.month.strftime("%Y-%m"),
            "排名": int(r.rank) if pd.notna(r.rank) else None,
            "厂商": r.maker,
            "销量": int(r.sales),
            "能源类别": r.energy_type,
            "依据及生效月": r.energy_note,
        }
        for r in d.itertuples()
    ]


def time_scope(series: pd.Series) -> dict:
    cutoff = view().month.max()
    return compute_time_scope(series, cutoff)


def get_forecast(
    vehicle: str,
    horizon: int = 6,
    energy_type: Optional[str] = None,
) -> dict:
    d = filtered_sales(energy_type)
    d = d[d.vehicle.eq(query_name(vehicle))]
    if d.empty:
        raise HTTPException(
            404, "没有找到该车型在当前能源类型筛选下的销量记录"
        )
    series = _series_for_vehicle(vehicle, energy_type)
    scope = time_scope(series)
    if scope["stale"]:
        raise HTTPException(409, scope["date_note"] + "请进入算法对比查看回测。")
    values = series.astype(float).values
    if len(values) < 8:
        raise HTTPException(
            400, "该车型历史月份少于8个月，暂不适合进行可靠预测"
        )
    fit_fn = _resolve_fit_forecast()
    forecast_values, model_name, metrics = fit_fn(values, horizon)
    future_idx = pd.date_range(
        series.index.max() + pd.offsets.MonthBegin(1),
        periods=horizon,
        freq="MS",
    )
    obs = observation_log(vehicle, energy_type, series)
    maker_name = str(d.iloc[-1]["maker"]) if not d.empty else "-"
    resolved_energy = (
        str(energy_type)
        if energy_type
        else (str(d.iloc[-1]["energy_type"]) if not d.empty else "新能源汽车")
    )
    return {
        "vehicle": vehicle,
        "maker": maker_name,
        "months": int(len(values)),
        **scope,
        "model": model_name,
        "selected_model": model_name,
        "energy_type": resolved_energy,
        "version": data_label(),
        "spec_revision": get_spec_rev(),
        "source_digest": BASEHASH[:12],
        "history_labels": month_text(pd.Series(series.index)),
        "history_values": [int(x) for x in values],
        "observations": obs,
        "basis_rows": obs,
        "forecast_labels": month_text(pd.Series(future_idx)),
        "forecast_values": [int(round(max(0, x))) for x in forecast_values],
        "metrics": metrics,
        "series_note": scope["date_note"],
        "note": scope["date_note"]
        + data_label()
        + "。预测结果为基于历史销量的统计估计，不代表实际销量承诺；从该车系最近连续月份末起算。绿色虚线代表预测，蓝线代表观察值。",
    }
