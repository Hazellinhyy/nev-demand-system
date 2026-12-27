"""三个月实验模型。只接收截至训练月的同口径车群，预测不读取任何检验月。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .algorithms import checked_forecast
from .metrics import _metrics

NAME = "车群季节修正"
ENERGY = "新能源汽车"
HORIZON = 3
HISTORY = 17
MIN_PEERS = 10
WEIGHTS = [1, 2, 3]
PARAMETERS = {
    "revision": 1,
    "energy_type": ENERGY,
    "horizon": HORIZON,
    "min_months": HISTORY,
    "min_peers": MIN_PEERS,
    "weights": WEIGHTS,
    "ratio_cap": 2,
    "seasonal_weight": 0.5,
}


def cohort_values(past: pd.DataFrame, origin: str) -> pd.DataFrame:
    """输入已排除歧义身份。仅以起点及此前的连续性确定车群，车辆在未来是否存续不影响入组。"""
    months = pd.date_range(end=origin + "-01", periods=HISTORY, freq="MS")
    cut = past.loc[past.month.isin(months)]
    panel = cut.pivot(index=["vehicle", "maker"], columns="month", values="sales")
    panel = panel.reindex(columns=months).dropna().sort_index()
    # 若起点为 2026-10，依次用 2025-08 至 10 月作分母、2025-11 至 2026-01 作分子。
    samples = panel.iloc[:, -15:-9]
    return samples.loc[samples.iloc[:, :3].sum(axis=1) > 0]


def factors(values: np.ndarray) -> list[float]:
    if values.ndim != 2 or values.shape[1] != 6 or len(values) < MIN_PEERS:
        raise ValueError("可核验车群少于 10 个车系，暂不使用车群季节修正。")
    level = np.mean(values[:, :3], axis=1)
    if np.any(level <= 0) or np.any(values < 0) or not np.all(np.isfinite(values)):
        raise ValueError("车群季节样本存在无效销量。")
    ratios = np.clip(values[:, 3:] / level[:, None], 0, PARAMETERS["ratio_cap"])
    median = np.median(ratios, axis=0)
    return (1.0 + PARAMETERS["seasonal_weight"] * (median - 1.0)).tolist()


def predict(values: np.ndarray, calibration: dict) -> np.ndarray:
    if len(values) < HISTORY:
        raise ValueError(f"{NAME}至少需要 {HISTORY} 个月连续销量。")
    multipliers = np.array(calibration["factors"], dtype=float)
    if (
        multipliers.shape != (HORIZON,)
        or not np.all(np.isfinite(multipliers))
        or np.any(multipliers < 0.5)
        or np.any(multipliers > 1.5)
        or calibration["peers"] < MIN_PEERS
    ):
        raise ValueError("车群季节参数无效。")
    level = float(np.average(values[-len(WEIGHTS) :], weights=WEIGHTS))
    return checked_forecast(level * multipliers, HORIZON)


def forecast(values: np.ndarray, context: dict) -> tuple[list[int], str, dict | None, str]:
    if context.get("parameters") != PARAMETERS:
        raise ValueError("车群模型参数版本不兼容，无法复算。")
    predicted = predict(values, context["fit"])
    metrics = None
    if context.get("validation"):
        past = values[:-HORIZON]
        scores = _metrics(values[-HORIZON:], predict(past, context["validation"]))
        metrics = {
            **scores,
            "train_months": len(past),
            "test_months": HORIZON,
            "validation_model": NAME,
        }
    return [int(round(p)) for p in predicted], NAME, metrics, NAME
