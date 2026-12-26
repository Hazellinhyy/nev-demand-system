from __future__ import annotations

import numpy as np

from .metrics import single_forecast_metrics
from .registry import LAGS, PRESETS, TREE_NAMES, WINDOWS

ALGORITHM_NAMES = list(PRESETS)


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
    if status is None:
        return True
    return bool(status.get("converged", status.get("success", True)))


def checked_forecast(prediction, steps: int) -> np.ndarray:
    values = np.asarray(prediction, dtype=float)
    if values.shape != (steps,) or not np.all(np.isfinite(values)):
        raise ValueError("预测序列长度不符或包含无效数值")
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
        period = params["period"]
        return (
            np.resize(values[-period:], steps)
            if len(values) >= period
            else np.repeat(float(np.mean(values)), steps)
        )
    if name == "移动平均":
        window = min(params["window"], len(values))
        return np.repeat(float(np.mean(values[-window:])), steps)
    if name in TREE_NAMES:
        return _recursive_ml(values, steps, name)
    if name == "Holt-Winters":
        from statsmodels.tsa.holtwinters import ExponentialSmoothing as estimator
    elif name == "ARIMA":
        from statsmodels.tsa.arima.model import ARIMA as estimator
    else:
        from statsmodels.tsa.statespace.sarimax import SARIMAX as estimator

    fit = estimator(values, **params).fit(**fit_params)
    if issues is not None and not _converged(fit):
        issues.append("拟合未收敛")
    return checked_forecast(fit.forecast(steps), steps)


def fit_forecast(values: np.ndarray, horizon: int):
    """Train/test on the last 12 observations, then refit to all data for future values."""
    from statsmodels.tsa.holtwinters import ExponentialSmoothing
    from statsmodels.tsa.statespace.sarimax import SARIMAX

    def model_predict(train, steps):
        if len(train) >= 36:
            try:
                model = SARIMAX(
                    train,
                    order=(1, 1, 1),
                    seasonal_order=(1, 1, 1, 12),
                    enforce_stationarity=False,
                    enforce_invertibility=False,
                )
                fit = model.fit(disp=False, maxiter=100)
                if not _converged(fit):
                    raise ValueError("拟合未收敛，使用备选模型")
                return checked_forecast(fit.forecast(steps=steps), steps), "SARIMA(1,1,1)(1,1,1,12)"
            except Exception:
                pass
        if len(train) >= 24:
            try:
                model = ExponentialSmoothing(
                    train,
                    trend="add",
                    seasonal="add",
                    seasonal_periods=12,
                    initialization_method="estimated",
                )
                fit = model.fit(optimized=True)
                if not _converged(fit):
                    raise ValueError("拟合未收敛，使用备选模型")
                return checked_forecast(fit.forecast(steps), steps), "Holt-Winters（加法季节模型）"
            except Exception:
                pass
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
