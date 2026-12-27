"""多模型对比用的预设值。模型执行、算法目录与快照共用这些常量。"""

from typing import TypedDict


class WeightedParameters(TypedDict):
    weights: tuple[int, ...]
    seasonal_weight: float
    ratio_cap: int
    period: int


LAGS = (1, 2, 3, 6, 12)
WINDOWS = (3, 6, 12)
TREE_FEATURES = {"lags": LAGS, "moving_averages": WINDOWS, "recursive": True}
SEASONAL_PERIOD = 12
MOVING_WINDOW = 3

# 每项为最短训练期、实际传给估计器的参数、拟合参数。
PRESETS = {
    "季节性朴素": (1, {"period": SEASONAL_PERIOD, "fallback": "均值"}, {}),
    "移动平均": (1, {"window": MOVING_WINDOW}, {}),
    "Holt-Winters": (
        24,
        dict(trend="add", seasonal="add", seasonal_periods=12, initialization_method="estimated"),
        dict(optimized=True),
    ),
    "ARIMA": (18, dict(order=(1, 1, 1)), {}),
    "SARIMA": (
        36,
        dict(
            order=(1, 1, 1),
            seasonal_order=(1, 1, 1, 12),
            enforce_stationarity=False,
            enforce_invertibility=False,
        ),
        dict(disp=False, maxiter=100),
    ),
    "随机森林": (
        24,
        dict(n_estimators=180, max_depth=7, min_samples_leaf=2, random_state=42, n_jobs=2),
        {},
    ),
    "梯度提升树": (
        24,
        dict(
            max_iter=120,
            learning_rate=0.06,
            max_leaf_nodes=15,
            min_samples_leaf=3,
            l2_regularization=1.0,
            random_state=42,
        ),
        {},
    ),
    "XGBoost": (
        24,
        dict(
            n_estimators=160,
            max_depth=4,
            learning_rate=0.04,
            subsample=0.85,
            colsample_bytree=0.9,
            objective="reg:squarederror",
            random_state=42,
            n_jobs=4,
        ),
        {},
    ),
}
# 旧八模型实验按原目录重建。新增候选只进入新版比较和推荐。
LEGACY_NAMES = tuple(PRESETS)
WEIGHTED = "季节修正加权均值"
WEIGHTED_PARAMS: WeightedParameters = {
    "weights": (1, 2, 3),
    "seasonal_weight": 0.33,
    "ratio_cap": 2,
    "period": SEASONAL_PERIOD,
}
PRESETS[WEIGHTED] = (len(WEIGHTED_PARAMS["weights"]), WEIGHTED_PARAMS, {})
TREE_NAMES = {"随机森林", "梯度提升树", "XGBoost"}


def compare_parameters() -> dict:
    return {
        name: {
            **params,
            **({"fit": fit} if fit else {}),
            **({"features": TREE_FEATURES} if name in TREE_NAMES else {}),
        }
        for name, (_, params, fit) in PRESETS.items()
    }
