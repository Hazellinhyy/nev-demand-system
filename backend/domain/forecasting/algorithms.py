from __future__ import annotations

import numpy as np

from .metrics import single_forecast_metrics

ALGORITHM_NAMES = [
    "季节性朴素",
    "移动平均",
    "Holt-Winters",
    "ARIMA",
    "SARIMA",
    "随机森林",
    "梯度提升树",
    "XGBoost",
]


def _lag_matrix(values: np.ndarray, max_lag: int = 12) -> tuple[np.ndarray, np.ndarray]:
    X, y = [], []
    for i in range(max_lag, len(values)):
        hist = values[:i]
        X.append(
            [hist[-lag] for lag in (1, 2, 3, 6, 12)]
            + [
                float(np.mean(hist[-3:])),
                float(np.mean(hist[-6:])),
                float(np.mean(hist[-12:])),
            ]
        )
        y.append(values[i])
    return np.asarray(X), np.asarray(y)


def _recursive_ml(train: np.ndarray, steps: int, kind: str) -> np.ndarray:
    from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor

    if kind == "XGBoost":
        try:
            from xgboost import XGBRegressor
        except (ImportError, OSError):
            raise ValueError(
                "未安装可选依赖 xgboost；可执行 pip install xgboost 后启用"
            )
        model = XGBRegressor(
            n_estimators=160,
            max_depth=4,
            learning_rate=0.04,
            subsample=0.85,
            colsample_bytree=0.9,
            objective="reg:squarederror",
            random_state=42,
            n_jobs=4,
        )
    else:
        model = (
            RandomForestRegressor(
                n_estimators=180,
                max_depth=7,
                min_samples_leaf=2,
                random_state=42,
                n_jobs=2,
            )
            if kind == "随机森林"
            else HistGradientBoostingRegressor(
                max_iter=120,
                learning_rate=0.06,
                max_leaf_nodes=15,
                min_samples_leaf=3,
                l2_regularization=1.0,
                random_state=42,
            )
        )
    X, y = _lag_matrix(train)
    if len(y) < 8:
        raise ValueError("可用于机器学习训练的滞后样本不足")
    model.fit(X, y)
    history = list(map(float, train))
    out = []
    for _ in range(steps):
        features = np.array(
            [
                [history[-lag] for lag in (1, 2, 3, 6, 12)]
                + [
                    float(np.mean(history[-3:])),
                    float(np.mean(history[-6:])),
                    float(np.mean(history[-12:])),
                ]
            ]
        )
        pred = max(0.0, float(model.predict(features)[0]))
        out.append(pred)
        history.append(pred)
    return np.asarray(out)


def _predict_named(
    values: np.ndarray, steps: int, name: str, issues: list | None = None
) -> np.ndarray:
    if name == "季节性朴素":
        return (
            np.resize(values[-12:], steps)
            if len(values) >= 12
            else np.repeat(float(np.mean(values)), steps)
        )
    if name == "移动平均":
        window = min(3, len(values))
        return np.repeat(float(np.mean(values[-window:])), steps)
    if name == "Holt-Winters":
        if len(values) < 24:
            raise ValueError("至少需要24个月历史数据")
        from statsmodels.tsa.holtwinters import ExponentialSmoothing

        fit = ExponentialSmoothing(
            values,
            trend="add",
            seasonal="add",
            seasonal_periods=12,
            initialization_method="estimated",
        ).fit(optimized=True)
        if issues is not None and not getattr(fit, "mle_retvals", {}).get(
            "converged", True
        ):
            issues.append("拟合未收敛")
        return np.maximum(0, np.asarray(fit.forecast(steps), dtype=float))
    if name == "ARIMA":
        if len(values) < 18:
            raise ValueError("至少需要18个月历史数据")
        from statsmodels.tsa.arima.model import ARIMA

        fit = ARIMA(values, order=(1, 1, 1)).fit()
        if issues is not None and not getattr(fit, "mle_retvals", {}).get(
            "converged", True
        ):
            issues.append("拟合未收敛")
        return np.maximum(0, np.asarray(fit.forecast(steps), dtype=float))
    if name == "SARIMA":
        if len(values) < 36:
            raise ValueError("至少需要36个月历史数据")
        from statsmodels.tsa.statespace.sarimax import SARIMAX

        fit = SARIMAX(
            values,
            order=(1, 1, 1),
            seasonal_order=(1, 1, 1, 12),
            enforce_stationarity=False,
            enforce_invertibility=False,
        ).fit(disp=False, maxiter=100)
        if issues is not None and not getattr(fit, "mle_retvals", {}).get(
            "converged", True
        ):
            issues.append("拟合未收敛")
        return np.maximum(0, np.asarray(fit.forecast(steps), dtype=float))
    if name in {"随机森林", "梯度提升树", "XGBoost"}:
        if len(values) < 24:
            raise ValueError("至少需要24个月历史数据")
        return _recursive_ml(values, steps, name)
    raise ValueError("未知算法")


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
                if not fit.mle_retvals.get("converged", True):
                    raise ValueError("拟合未收敛，使用备选模型")
                return np.maximum(
                    0, np.asarray(fit.forecast(steps=steps), dtype=float)
                ), "SARIMA(1,1,1)(1,1,1,12)"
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
                return np.maximum(
                    0, np.asarray(fit.forecast(steps), dtype=float)
                ), "Holt-Winters（加法季节模型）"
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
