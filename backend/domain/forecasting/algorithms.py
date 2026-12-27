from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, TypeGuard

import numpy as np

from .metrics import single_forecast_metrics
from .registry import (
    LAGS,
    MOVING_WINDOW,
    PRESETS,
    SEASONAL_PERIOD,
    TREE_NAMES,
    WEIGHTED,
    WEIGHTED_PARAMS,
    WINDOWS,
)

ALGORITHM_NAMES = list(PRESETS)
# SARIMA(1,1,1)(1,1,1,12) 起始值估计需要先差分 13 个月，再为季节 MA 保留 36 个滞后。
SARIMA_SEASONAL_START = 13 + 36 + 1
SARIMA_INITIALIZATION = "训练不足 50 个月时仅将季节 AR、MA 的起始值设为零，拟合时仍估计两项。"
# 接口中的销量按整数辆显示。此处只约束浏览器 Number 的精度，不估计市场容量。
MAX_SAFE_INTEGER = 2**53 - 1


class ForecastRangeError(ValueError):
    """模型发散，结果不能作为整数销量往返传输。"""


class FittedModel(Protocol):
    mle_retvals: Mapping[str, object]

    def forecast(self, steps: int, /) -> object: ...


def is_fitted_model(value: object) -> TypeGuard[FittedModel]:
    """statsmodels.fit 也可能只返回参数数组，预测只接受含诊断的拟合对象。"""
    return isinstance(getattr(value, "mle_retvals", None), Mapping) and callable(
        getattr(value, "forecast", None)
    )


def _lag_matrix(values: np.ndarray, max_lag: int = 12) -> tuple[np.ndarray, np.ndarray]:
    X, y = [], []
    for i in range(max_lag, len(values)):
        hist = values[:i]
        X.append(
            [hist[-lag] for lag in LAGS] + [float(np.mean(hist[-window:])) for window in WINDOWS]
        )
        y.append(values[i])
    return np.asarray(X), np.asarray(y)


def _recursive_ml(train: np.ndarray, steps: int, kind: str) -> np.ndarray:
    from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor

    if kind == "XGBoost":
        try:
            from xgboost import XGBRegressor
        except (ImportError, OSError):
            raise ValueError("未安装可选依赖 xgboost；可执行 pip install xgboost 后启用")
        estimator = XGBRegressor
    else:
        estimator = RandomForestRegressor if kind == "随机森林" else HistGradientBoostingRegressor
    model = estimator(**PRESETS[kind][1])
    X, y = _lag_matrix(train)
    if len(y) < 8:
        raise ValueError("可用于机器学习训练的滞后样本不足")
    model.fit(X, y)
    history = list(map(float, train))
    out = []
    for _ in range(steps):
        features = np.array(
            [
                [history[-lag] for lag in LAGS]
                + [float(np.mean(history[-window:])) for window in WINDOWS]
            ]
        )
        pred = float(checked_forecast(model.predict(features), 1)[0])
        out.append(pred)
        history.append(pred)
    return np.asarray(out)


def _converged(fit) -> bool:
    """状态空间模型用 converged，Holt-Winters 的优化器返回 success。"""
    status = getattr(fit, "mle_retvals", None)
    if not isinstance(status, Mapping):
        return False
    flag = status.get("converged", status.get("success"))
    return isinstance(flag, (bool, np.bool_)) and bool(flag)


def _sarima_start_params(values: np.ndarray) -> np.ndarray | None:
    """短序列显式实现原估计器的初值回退，长序列仍由完整模型初始化。"""
    if len(values) >= SARIMA_SEASONAL_START:
        return None
    from statsmodels.tsa.statespace.sarimax import SARIMAX

    # 保留原阶数与差分，先估计普通 AR、MA 和残差方差。只取初值，不拟合第二个模型。
    params = {**PRESETS["SARIMA"][1], "seasonal_order": (0, 1, 0, 12)}
    ar, ma, variance = SARIMAX(values, **params).start_params
    return np.array([ar, ma, 0.0, 0.0, variance])


def _weighted_reference(values: np.ndarray) -> float:
    period, window = WEIGHTED_PARAMS["period"], len(WEIGHTED_PARAMS["weights"])
    if len(values) < period + window:
        return 0.0
    return float(np.mean(values[-period - window : -period]))


def effective_model(values: np.ndarray, name: str) -> str:
    """区分用户选择的算法与该训练窗口实际可用的季节基线。"""
    if name == "季节性朴素" and len(values) < SEASONAL_PERIOD:
        return "历史均值（不足 12 个月）"
    if name == WEIGHTED and _weighted_reference(values) <= 0:
        return "近三月加权均值（无有效同期基数）"
    return name


def checked_forecast(prediction, steps: int) -> np.ndarray:
    values = np.asarray(prediction, dtype=float)
    if values.shape != (steps,) or not np.all(np.isfinite(values)):
        raise ValueError("预测序列长度不符或包含无效数值")
    if np.any(np.abs(values) > MAX_SAFE_INTEGER):
        raise ForecastRangeError("预测值超出网页可精确表示的整数范围，请核对模型拟合。")
    return np.maximum(0, values)


def _predict_named(
    values: np.ndarray, steps: int, name: str, issues: list | None = None
) -> np.ndarray:
    if name not in PRESETS:
        raise ValueError("未知算法")
    minimum, params, fit_params = PRESETS[name]
    if len(values) < minimum:
        raise ValueError(f"至少需要{minimum}个月历史数据")
    if name == "季节性朴素":
        period = SEASONAL_PERIOD
        return (
            np.resize(values[-period:], steps)
            if len(values) >= period
            else np.repeat(float(np.mean(values)), steps)
        )
    if name == "移动平均":
        window = min(MOVING_WINDOW, len(values))
        return np.repeat(float(np.mean(values[-window:])), steps)
    if name == WEIGHTED:
        # 初始水平按从远到近的三个月加权。只读取训练期内的上年同期，
        # 不使用任何目标月销量。去年基数为零或历史不足时仅用近期水平。
        weights = np.asarray(WEIGHTED_PARAMS["weights"], dtype=float)
        level = float(np.average(values[-len(weights) :], weights=weights))
        p = WEIGHTED_PARAMS["period"]
        reference = _weighted_reference(values)
        if reference <= 0:
            return np.full(steps, level)
        ratios = np.clip(np.resize(values[-p:], steps) / reference, 0, WEIGHTED_PARAMS["ratio_cap"])
        return checked_forecast(
            level * (1 + WEIGHTED_PARAMS["seasonal_weight"] * (ratios - 1)), steps
        )
    if name in TREE_NAMES:
        return _recursive_ml(values, steps, name)
    if name == "Holt-Winters":
        from statsmodels.tsa.holtwinters import ExponentialSmoothing as estimator
    elif name == "ARIMA":
        from statsmodels.tsa.arima.model import ARIMA as estimator
    else:
        from statsmodels.tsa.statespace.sarimax import SARIMAX as estimator

    # 直接读取本次优化状态，每折明确标记或拒绝未收敛结果，避免依赖进程级警告过滤。
    if name == "ARIMA":
        fit_params = {**fit_params, "method_kwargs": {"warn_convergence": False}}
    elif name == "SARIMA":
        fit_params = {
            **fit_params,
            "warn_convergence": False,
            "start_params": _sarima_start_params(values),
        }
    fit = estimator(values, **params).fit(**fit_params)
    if not is_fitted_model(fit):
        raise ValueError("模型未返回完整的拟合状态或预测方法")
    if not _converged(fit):
        if issues is None:
            raise ValueError("拟合未收敛")
        issues.append("拟合未收敛")
    return checked_forecast(fit.forecast(steps), steps)


def fit_forecast(values: np.ndarray, horizon: int):
    """按最近最多 12 个月验证，再用全样本拟合。两次都按既有顺序自动选择。"""

    def model_predict(train, steps):
        for name, label in (
            ("SARIMA", "SARIMA(1,1,1)(1,1,1,12)"),
            ("Holt-Winters", "Holt-Winters（加法季节模型）"),
        ):
            if len(train) < PRESETS[name][0]:
                continue
            try:
                # 不传 issues，未收敛时由同一预测函数拒绝该结果并尝试下一候选。
                return _predict_named(train, steps, name), label
            except (
                ValueError,
                RuntimeError,
                ArithmeticError,
                np.linalg.LinAlgError,
                ImportError,
                OSError,
            ):
                continue
        if len(train) >= 12:
            last = np.asarray(train[-12:], dtype=float)
            reps = np.resize(last, steps)
            return np.maximum(0, reps), "季节性朴素基线（最近12个月循环）"
        mean = float(np.mean(train)) if len(train) else 0.0
        return np.maximum(0, np.repeat(mean, steps)), "均值基线（样本不足）"

    n = len(values)
    test_size = min(12, max(1, n // 5)) if n >= 10 else 0
    metrics = None
    if test_size and n - test_size >= 8:
        pred, validation_model = model_predict(values[:-test_size], test_size)
        actual = values[-test_size:]
        metrics = single_forecast_metrics(actual, pred, test_size, validation_model)
    forecast, model_name = model_predict(values, horizon)
    return forecast, model_name, metrics
