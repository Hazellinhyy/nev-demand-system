"""同一车系的直接多步外层检验。输入须按月对齐，其他车系统计须排除目标车。"""

from __future__ import annotations

import math
import re
from typing import TypedDict

import numpy as np

from .algorithms import MAX_SAFE_INTEGER, _predict_named, checked_forecast
from .metrics import _metrics

_HORIZONS = (1, 3, 6, 12)
_HISTORY = 12
_MIN_ROWS = 12
_MIN_PRICES = 6
_ALPHA = 10.0
_NAMES = {
    "average": "近三月均值",
    "seasonal": "去年同期",
    "sales": "自身销量",
    "calendar": "销量 + 日历",
    "market": "销量 + 日历 + 市场",
    "price": "销量 + 日历 + 市场 + 报价",
}
_PROTOCOL = (
    "按预测周期向前取最近 2 至 5 个不重叠窗口，逐折扩窗，所有方法使用相同实绩。"
    "每一步独立拟合岭回归，固定 α=10，只用该折该步训练样本标准化，至少 12 条训练样本。"
    "依次加入目标月日历、起点其他车系销量和数量、同来源报价偏差及缺失标志。"
    "报价不足或同来源内无变化的折沿用市场模型。误差按未取整预测合并计算。"
    "按月度观测回顾，无法还原当时的发布时滞或历史修订。销量是需求代理，无法估计未满足需求。"
)


class _Window(TypedDict):
    train_end: str
    months: list[str]
    actual: list[int]
    predictions: dict[str, list[float]]
    price_used: bool


def _month_index(month: str) -> int:
    if not isinstance(month, str) or not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month):
        raise ValueError("月份应为 YYYY-MM")
    return int(month[:4]) * 12 + int(month[5:]) - 1


def _valid_price(value: float | None) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0 < value <= MAX_SAFE_INTEGER
        and math.isfinite(value)
    )


def _price_issue(prices: np.ndarray, sources: np.ndarray) -> str:
    """只在最长步也有目标值的训练行上判定，不能包含待预测起点本身。"""
    valid = np.isfinite(prices)
    if valid.sum() < _MIN_PRICES:
        return f"共同训练起点的有效报价不足 {_MIN_PRICES} 个月，未加入报价。"

    def varies(rows: np.ndarray) -> bool:
        return len(rows) > 1 and not math.isclose(float(rows.max()), float(rows.min()))

    if not varies(prices[valid]):
        return "共同训练起点的有效报价没有变化，未加入报价。"
    if not any(varies(prices[valid & (sources == s)]) for s in np.unique(sources)):
        return "有效报价只在数据来源切换时变化，同一来源内没有变化，未加入报价。"
    return ""


def _price_features(prices: np.ndarray, sources: np.ndarray, step: int) -> np.ndarray:
    """各来源独立中心化。缺失值或新来源没有训练报价时，偏差置零并标记缺失。"""
    deviation = np.zeros(len(prices))
    missing = np.ones(len(prices))
    for source in np.unique(sources[:-step]):
        observed = (sources == source) & np.isfinite(prices)
        train = prices[:-step][observed[:-step]]
        if len(train):
            deviation[observed] = prices[observed] - train.mean()
            missing[observed] = 0
    return np.column_stack((deviation, missing))


def _ridge(features: np.ndarray, targets: np.ndarray) -> float:
    """目标已按步长向前对齐。截距不惩罚，常量列对预测无贡献。"""
    train = features[: len(targets)]
    center = train.mean(axis=0)
    scale = train.std(axis=0)
    # 常量列的浮点均值可能有舍入差，避免将该误差标准化为信号。
    constant = (np.ptp(train, axis=0) == 0) | (scale == 0)
    scale[constant] = 1.0
    x = (train - center) / scale
    x_next = (features[-1] - center) / scale
    x[:, constant] = 0
    x_next[constant] = 0
    mean = targets.mean()
    gram = x.T @ x + _ALPHA * np.eye(x.shape[1])
    beta = np.linalg.solve(gram, x.T @ (targets - mean))
    return float(mean + x_next @ beta)


def _own_features(sales: np.ndarray) -> np.ndarray:
    history = np.lib.stride_tricks.sliding_window_view(sales, _HISTORY)
    return np.column_stack(
        (
            history[:, -1],
            history[:, -3:].mean(axis=1),
            history.mean(axis=1),
            history[:, -6:].std(axis=1),
        )
    )


def _calendar_features(own: np.ndarray, months: np.ndarray, step: int) -> np.ndarray:
    angle = ((months[_HISTORY - 1 :] + step) % 12) * (math.pi / 6)
    return np.column_stack((own, np.sin(angle), np.cos(angle)))


def _forecast(
    months: np.ndarray,
    sales: np.ndarray,
    market: np.ndarray,
    prices: np.ndarray,
    sources: np.ndarray,
    horizon: int,
) -> tuple[dict[str, list[float]], str]:
    """调用者只传起点及以前的前缀。每个特征行代表一个历史预测起点 t。"""
    paths = {
        "average": _predict_named(sales, horizon, "移动平均").tolist(),
        "seasonal": _predict_named(sales, horizon, "季节性朴素").tolist(),
    }
    own = _own_features(sales)
    start = _HISTORY - 1
    quotes, groups = prices[start:], sources[start:]
    price_issue = _price_issue(quotes[:-horizon], groups[:-horizon])
    for step in range(1, horizon + 1):
        # 只有日历可以前推。训练行 t 的标签必须为已知的 t+step，最后一行仅用于外推。
        target = sales[start + step :]
        calendar = _calendar_features(own, months, step)
        context = np.column_stack((calendar, market[start:]))
        for key, features in (("sales", own), ("calendar", calendar), ("market", context)):
            paths.setdefault(key, []).append(_ridge(features, target))
        if price_issue:
            predicted = paths["market"][-1]
        else:
            extra = _price_features(quotes, groups, step)
            predicted = _ridge(np.column_stack((context, extra)), target)
        paths.setdefault("price", []).append(predicted)
    return {k: checked_forecast(v, horizon).tolist() for k, v in paths.items()}, price_issue


def evaluate(
    months: list[str],
    sales: list[int],
    other_sales: list[int],
    competitors: list[int],
    prices: list[float | None],
    horizon: int,
    price_break: str | None = None,
) -> dict:
    """返回未取整的历史逐折预测、配对误差及最终整数路径。各步参数固定，不做选优。"""
    if type(horizon) is not int or horizon not in _HORIZONS:
        raise ValueError("预测周期仅支持 1、3、6、12 个月")
    size = len(months)
    if any(len(column) != size for column in (sales, other_sales, competitors, prices)):
        raise ValueError("销量、其他车系销量、数量和报价须与月份一一对应")
    indexes = np.asarray([_month_index(m) for m in months], dtype=int)
    if np.any(np.diff(indexes) != 1):
        raise ValueError("需按时间升序提供连续月份，不可补零或重复")
    for column in (sales, other_sales, competitors):
        if any(type(n) is not int or not 0 <= n <= MAX_SAFE_INTEGER for n in column):
            raise ValueError("销量及其他车系数量必须为可精确表示的非负整数")
    sources = (
        indexes >= _month_index(price_break) if price_break is not None else np.zeros(size, bool)
    )
    quotes = np.asarray([v if _valid_price(v) else np.nan for v in prices], dtype=float)

    # 最长步每条样本占用 12 月历史和 h 月标签，随后另留至少两个外层窗口。
    min_train = _HISTORY - 1 + horizon + _MIN_ROWS
    minimum = min_train + 2 * horizon
    result = {
        "available": False,
        "reason": "",
        "horizon": horizon,
        "min_months": minimum,
        "folds": 0,
        "points": 0,
        "methods": [],
        "windows": [],
        "price_used": False,
        "price_count": int(np.isfinite(quotes).sum()),
        "price_folds": 0,
        "price_reason": "",
        "protocol": _PROTOCOL,
    }
    if size < minimum:
        result["reason"] = (
            f"{horizon} 个月预测至少需要 {minimum} 个月连续记录，"
            f"其中首折至少训练 {min_train} 个月，另留两折检验。当前只有 {size} 个月。"
        )
        return result

    values = np.asarray(sales, dtype=float)
    market = np.column_stack((other_sales, competitors)).astype(float)

    def at(end: int):
        return _forecast(
            indexes[:end], values[:end], market[:end], quotes[:end], sources[:end], horizon
        )

    folds = min(5, (size - min_train) // horizon)
    windows: list[_Window] = []
    for end in range(size - folds * horizon, size, horizon):
        predictions, issue = at(end)
        windows.append(
            {
                "train_end": months[end - 1],
                "months": months[end : end + horizon],
                "actual": sales[end : end + horizon],
                "predictions": predictions,
                "price_used": not issue,
            }
        )

    future, price_issue = at(size)
    actual = values[-folds * horizon :]
    denominator = float(actual.sum())
    methods = []
    for key, name in _NAMES.items():
        if key == "price" and price_issue:
            continue
        predicted = np.concatenate([w["predictions"][key] for w in windows])
        metrics = _metrics(actual, predicted)
        methods.append(
            {
                "key": key,
                "name": name,
                "mae": metrics["mae"],
                "rmse": metrics["rmse"],
                "smape": metrics["smape"],
                "wape": round(100 * float(np.abs(actual - predicted).sum()) / denominator, 3)
                if denominator
                else None,
                "forecast": [int(round(v)) for v in future[key]],
            }
        )
    result.update(
        available=True,
        folds=folds,
        points=folds * horizon,
        methods=methods,
        windows=windows,
        price_used=not price_issue,
        price_reason=price_issue,
        price_folds=sum(w["price_used"] for w in windows),
    )
    return result
