from __future__ import annotations

from typing import Optional

import pandas as pd
from fastapi import HTTPException

from ..domain import forecasting
from ..domain.forecasting import (
    compute_time_scope,
    extract_last_contiguous_series,
)
from ..domain.teacher_schema import key
from .market_service import (
    MarketSnapshot,
    current_snapshot,
    filtered_sales,
    month_text,
    query_name,
    vehicle_code,
)


def _vehicle_rows(
    vehicle: str, energy_type: Optional[str], snapshot: MarketSnapshot
) -> pd.DataFrame:
    d = filtered_sales(energy_type, snapshot)
    d = d[d.vehicle.eq(query_name(vehicle, snapshot.sales))]
    if d.empty:
        raise HTTPException(
            404, "没有找到该车型在当前能源类型筛选下的销量记录"
        )
    # 车系请求没有厂商和编号参数。身份不唯一时拒绝合计，禁止将不同车系拼接为连续序列。
    codes = set(d.vehicle_id.map(vehicle_code)) - {""}
    if d.month.duplicated().any() or d.maker.map(key).nunique() > 1 or len(codes) > 1:
        raise HTTPException(409, "同名车系存在多条月记录、不同厂商或不同编号，请核验数据或调整筛选范围。")
    return d


def _series_for_vehicle(vehicle: str, energy_type: Optional[str]) -> pd.Series:
    return extract_last_contiguous_series(_vehicle_rows(vehicle, energy_type, current_snapshot()))


def _observations(rows: pd.DataFrame, series: pd.Series) -> list[dict]:
    d = rows[rows.month.isin(series.index)].sort_values(["month", "rank"])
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


def time_scope(series: pd.Series, snapshot: MarketSnapshot | None = None) -> dict:
    return compute_time_scope(series, (snapshot or current_snapshot()).cutoff)


def capture_history(vehicle: str, energy_type: Optional[str], snapshot: MarketSnapshot):
    rows = _vehicle_rows(vehicle, energy_type, snapshot)
    series = extract_last_contiguous_series(rows)
    return rows, series, time_scope(series, snapshot), _observations(rows, series)


def get_forecast(
    vehicle: str,
    horizon: int = 6,
    energy_type: Optional[str] = None,
) -> dict:
    snapshot = current_snapshot()
    d, series, scope, obs = capture_history(vehicle, energy_type, snapshot)
    if scope["stale"]:
        raise HTTPException(409, scope["date_note"] + "请进入算法对比查看回测。")
    values = series.astype(float).values
    if len(values) < 8:
        raise HTTPException(
            400, "该车型历史月份少于8个月，暂不适合进行可靠预测"
        )
    forecast_values, model_name, metrics = forecasting.fit_forecast(values, horizon)
    future_idx = pd.date_range(
        series.index.max() + pd.offsets.MonthBegin(1),
        periods=horizon,
        freq="MS",
    )
    maker_name = str(d.iloc[-1]["maker"])
    resolved_energy = str(energy_type or d.iloc[-1]["energy_type"])
    return {
        "vehicle": vehicle,
        "maker": maker_name,
        "months": int(len(values)),
        **scope,
        "model": model_name,
        "selected_model": model_name,
        "energy_type": resolved_energy,
        **snapshot.metadata(),
        "history_labels": month_text(pd.Series(series.index)),
        "history_values": [int(x) for x in values],
        "observations": obs,
        "basis_rows": obs,
        "forecast_labels": month_text(pd.Series(future_idx)),
        "forecast_values": [int(round(max(0, x))) for x in forecast_values],
        "metrics": metrics,
        "series_note": scope["date_note"],
        "note": scope["date_note"]
        + snapshot.label
        + "。预测结果为基于历史销量的统计估计，不代表实际销量承诺；从该车系最近连续月份末起算。绿色虚线代表预测，蓝线代表观察值。",
    }
