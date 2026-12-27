from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd
from fastapi import HTTPException

from ..domain import forecasting
from ..domain.forecasting import (
    compute_time_scope,
    extract_last_contiguous_series,
    peer,
)
from ..domain.forecasting.algorithms import (
    SARIMA_INITIALIZATION,
    SARIMA_SEASONAL_START,
    ForecastRangeError,
    checked_forecast,
    effective_model,
)
from ..domain.forecasting.registry import PRESETS
from ..domain.forecasting.validation import last_observation
from . import peer_forecast
from .market_service import (
    MarketSnapshot,
    current_snapshot,
    filtered_sales,
    month_text,
    query_name,
    vehicle_identity,
)


def _vehicle_rows(
    vehicle: str, energy_type: Optional[str], snapshot: MarketSnapshot
) -> pd.DataFrame:
    d = filtered_sales(energy_type, snapshot)
    d = d.loc[d.vehicle.eq(query_name(vehicle, snapshot.sales))]
    if d.empty:
        raise HTTPException(404, "没有找到该车型在当前能源类型筛选下的销量记录")
    # 车系请求没有厂商和编号参数。身份不唯一时拒绝合计，禁止将不同车系拼接为连续序列。
    ambiguous, _ = vehicle_identity(d)
    if ambiguous:
        raise HTTPException(
            409, "同名车系存在多条月记录、不同厂商或不同编号，请核验数据或调整筛选范围。"
        )
    return d


def _series_for_vehicle(vehicle: str, energy_type: Optional[str]) -> pd.Series:
    return extract_last_contiguous_series(_vehicle_rows(vehicle, energy_type, current_snapshot()))


def _observations(rows: pd.DataFrame, series: pd.Series) -> list[dict]:
    columns = ["month", "rank", "maker", "sales", "energy_type", "energy_note"]
    d = rows.loc[rows.month.isin(series.index), columns].sort_values(["month", "rank"])
    return [
        {
            "月份": month.strftime("%Y-%m"),
            "排名": int(rank) if pd.notna(rank) else None,
            "厂商": maker,
            "销量": int(sales),
            "能源类别": energy_type,
            "依据及生效月": energy_note,
        }
        for month, rank, maker, sales, energy_type, energy_note in d.itertuples(
            index=False, name=None
        )
    ]


def time_scope(series: pd.Series, snapshot: MarketSnapshot | None = None) -> dict:
    return compute_time_scope(series, (snapshot or current_snapshot()).cutoff)


def capture_history(vehicle: str, energy_type: Optional[str], snapshot: MarketSnapshot):
    rows = _vehicle_rows(vehicle, energy_type, snapshot)
    series = extract_last_contiguous_series(rows)
    return rows, series, time_scope(series, snapshot), _observations(rows, series)


AUTO_ALGORITHM = "auto"


def named_metrics(values: np.ndarray, name: str, minimum: int) -> Optional[dict]:
    """指定算法时按时间顺序留出最近月份，与模型比较使用同一切分规则。"""
    size = len(values)
    test_size = min(12, max(3, size // 5))
    if size - test_size < minimum:
        return None
    try:
        issues = []
        pred = checked_forecast(
            forecasting._predict_named(values[:-test_size], test_size, name, issues), test_size
        )
        if issues:
            return None
    except (ValueError, RuntimeError, ArithmeticError, np.linalg.LinAlgError, ImportError, OSError):
        return None
    return {
        **forecasting._metrics(values[-test_size:], pred),
        "test_months": test_size,
        "train_months": size - test_size,
        "validation_model": effective_model(values[:-test_size], name),
    }


def get_history(vehicle: str, energy_type: Optional[str] = None) -> dict:
    """预测流程第二步：先核对历史销量，不触发任何模型拟合。"""
    snapshot = current_snapshot()
    d, series, scope, obs = capture_history(vehicle, energy_type, snapshot)
    labels = month_text(pd.Series(series.index))
    return {
        "vehicle": str(d.iloc[0].vehicle),
        "maker": obs[-1]["厂商"],
        "energy_type": obs[-1]["能源类别"],
        "history_months": len(series),
        "version_digest": snapshot.version_digest,
        "history_labels": labels,
        "history_values": [int(x) for x in series],
        "observations": obs,
        **scope,
        "version": snapshot.label,
        "version_key": snapshot.version_key,
    }


def estimate(
    values: np.ndarray, horizon: int, algorithm: str | None, *, peer_inputs: dict | None = None
):
    """实时预测与归档重跑共用的纯序列计算，不查询当前市场。"""
    if len(values) < 8:
        raise HTTPException(400, "该车型历史月份少于8个月，暂不适合进行可靠预测")
    selected = (algorithm or AUTO_ALGORITHM).strip()
    if selected == peer.NAME:
        if horizon != peer.HORIZON or not peer_inputs:
            raise HTTPException(409, "该实验缺少三个月车群参数，无法复算。")
        try:
            return peer.forecast(values, peer_inputs)
        except ForecastRangeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(409, "车群参数不完整或版本不符，无法复算。") from exc
    if selected == AUTO_ALGORITHM:
        forecast_values, model_name, metrics = forecasting.fit_forecast(values, horizon)
        if metrics:
            metrics["train_months"] = len(values) - metrics["test_months"]
        selected = None
    else:
        # 沿用模型比较的同一套算法与参数，只更换执行入口，不改变任何拟合逻辑。
        if selected not in PRESETS:
            raise HTTPException(400, "未知算法，请从算法目录中重新选择")
        minimum = PRESETS[selected][0]
        if len(values) < minimum:
            raise HTTPException(
                400, f"{selected} 至少需要 {minimum} 个月连续销量，当前只有 {len(values)} 个月"
            )
        try:
            issues = []
            forecast_values = checked_forecast(
                forecasting._predict_named(values, horizon, selected, issues), horizon
            )
            if issues:
                raise HTTPException(
                    409,
                    f"{selected} 使用完整历史拟合未收敛，未生成预测。请更换算法或使用自动选择。",
                )
            metrics = named_metrics(values, selected, minimum)
        except ForecastRangeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (
            ValueError,
            RuntimeError,
            ArithmeticError,
            np.linalg.LinAlgError,
            ImportError,
            OSError,
        ) as exc:
            if selected == "XGBoost" and "xgboost" in str(exc).lower():
                raise HTTPException(
                    400, "当前环境无法加载 XGBoost，请核对可选依赖或更换算法。"
                ) from exc
            raise HTTPException(
                400, f"{selected} 未能产生完整有效的预测，请核对样本或更换算法。"
            ) from exc
        model_name = effective_model(values, selected)
    return (
        [int(round(x)) for x in checked_forecast(forecast_values, horizon)],
        model_name,
        metrics,
        selected,
    )


def model_note(algorithm: str | None, model: str, months: int, metrics: dict | None) -> str:
    """实际执行的回退策略与标定方法，供单车页和归档报告共同说明。"""
    if algorithm and model != algorithm:
        return f"选择了{algorithm}，当前历史只能使用{model}。"
    selection = (
        f"按所选算法 {algorithm} 重新拟合全部连续月份。"
        if algorithm
        else "按可用样本长度与收敛状态自动选择，留出验证和最终拟合分别选模。"
    )
    if model.startswith("SARIMA") and months < SARIMA_SEASONAL_START:
        return selection + SARIMA_INITIALIZATION
    if (
        metrics
        and metrics["validation_model"].startswith("SARIMA")
        and (metrics.get("train_months") or months - metrics["test_months"]) < SARIMA_SEASONAL_START
    ):
        return selection + "留出检验中，" + SARIMA_INITIALIZATION
    return selection


def get_forecast(
    vehicle: str,
    horizon: int = 6,
    energy_type: Optional[str] = None,
    algorithm: Optional[str] = None,
) -> dict:
    snapshot = current_snapshot()
    d, series, scope, obs = capture_history(vehicle, energy_type, snapshot)
    if scope["stale"]:
        raise HTTPException(409, scope["date_note"] + "请进入模型比较查看回测。")
    values = series.to_numpy(dtype=float)
    peer_inputs = None
    if (algorithm or "").strip() == peer.NAME:
        peer_inputs = peer_forecast.inputs(snapshot, energy_type, series, horizon)
    forecast_values, model_name, metrics, selected = estimate(
        values, horizon, algorithm, peer_inputs=peer_inputs
    )
    future_idx = pd.date_range(
        last_observation(series) + pd.offsets.MonthBegin(1),
        periods=horizon,
        freq="MS",
    )
    # 固定实际读取的车系名与筛选范围，避免把末月能源类别当作整段训练数据的筛选条件。
    return {
        "vehicle": str(d.iloc[0].vehicle),
        "maker": obs[-1]["厂商"],
        "months": int(len(values)),
        **scope,
        "model": model_name,
        "selected_model": model_name,
        "algorithm": selected,
        "energy_type": energy_type or "全部能源类型",
        **snapshot.metadata(),
        "history_labels": month_text(pd.Series(series.index)),
        "history_values": [int(x) for x in values],
        "observations": obs,
        "basis_rows": obs,
        "forecast_labels": month_text(pd.Series(future_idx)),
        "forecast_values": forecast_values,
        "metrics": metrics,
        "peer_inputs": peer_inputs,
        "series_note": scope["date_note"],
        "note": scope["date_note"]
        + (
            peer_forecast.explanation(peer_inputs)
            if peer_inputs
            else model_note(selected, model_name, len(values), metrics)
        )
        + snapshot.label
        + "。从该车系最近连续销量记录的下一个月起预测。预测值为统计估计，不能替代实际销量。"
        "当前算法不提供预测区间，结果中不展示区间。",
    }
