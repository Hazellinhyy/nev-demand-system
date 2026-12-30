"""同一市场基准逐项加因子。各预测起点独立选取当时可用的观测，绝不顺延到目标月。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TypedDict

import numpy as np

from .algorithms import checked_forecast
from .context import _HISTORY, _calendar_features, _month_index, _own_features, _ridge
from .policy import policy_features

MIN_OBS = 6
_START = _HISTORY - 1
_POLICY = ("tax_relief_rate", "tax_cut_next_month", "scrap_cap_yuan")
_KEYS = ("policy", "charging", "price", "attention")
_METHODS = (*_KEYS, "combined")
PROTOCOL = (
    "在销量、日历、同行基准上逐项加入信号，四项合用要求每一步四项都可用。"
    "逐折扩窗直接多步岭回归，α=10。每列至少有 6 个有效训练期且有变动。"
    "训练中缺失值仅用该折该步已观测训练均值居中，预测起点缺值则停用该列。"
    "一折有一步不可用就整折跳过。仅用成对的同一批实绩比较，至少两折才汇总。"
    "不同因素的可检验月份可能不同。正的误差降幅表示误差降低，不说明因果。"
)


class Signal(TypedDict):
    value: float
    month: str
    available: str
    url: str


def advance(month: str, step: int) -> str:
    year, offset = divmod(_month_index(month) + step, 12)
    return f"{year:04d}-{offset + 1:02d}"


def as_of(rows: Sequence[Signal], origin: str) -> Signal | None:
    """取起点月末前已公布的最近统计月，最多滞后两个自然月。"""
    lower = advance(origin, -2)
    return next(
        (
            r
            for r in reversed(rows)
            if lower <= r["month"] < origin and r["available"][:7] <= origin
        ),
        None,
    )


class FactorBook:
    """同一批车系共用外部资料与月份索引，缓存随本次回测释放。"""

    def __init__(self, events: list[dict], series: dict[str, list[Signal]]):
        self.events = events
        self.series = {k: sorted(series.get(k, []), key=lambda r: r["month"]) for k in _KEYS[1:]}
        self.monthly: dict[str, dict[str, Signal | None]] = {}
        self.schedule: dict[tuple[str, str], dict] = {}

    def measures(self, origin: str) -> dict[str, Signal | None]:
        if origin not in self.monthly:
            self.monthly[origin] = {k: as_of(v, origin) for k, v in self.series.items()}
        return self.monthly[origin]

    def policy(self, origin: str, target: str) -> dict:
        if (origin, target) not in self.schedule:
            self.schedule[origin, target] = policy_features(self.events, origin, target)
        return self.schedule[origin, target]


def _column(values: np.ndarray, count: int, distinct: int) -> tuple[np.ndarray | None, str]:
    train = values[:count]
    known = train[np.isfinite(train)]
    if not np.isfinite(values[-1]):
        return None, "起点缺少可用观测或目标月规则尚未公布"
    if len(known) < MIN_OBS or distinct < MIN_OBS:
        return None, f"有效训练期不足 {MIN_OBS} 个"
    if np.ptp(known) == 0:
        return None, "训练期内没有变化"
    # 不在原始表补值。只在训练矩阵中用本步训练均值处理早期未覆盖月份。
    return np.where(np.isfinite(values), values, known.mean()), ""


def _prepare(
    book: FactorBook, months: list[str], horizon: int
) -> tuple[list[dict], dict[str, np.ndarray], list[dict[str, np.ndarray]]]:
    readings = [book.measures(m) for m in months]
    series = {
        k: np.asarray(
            [obs["value"] if (obs := row[k]) else np.nan for row in readings], dtype=float
        )
        for k in book.series
    }
    steps = []
    for step in range(1, horizon + 1):
        rules = [book.policy(m, advance(m, step)) for m in months]
        steps.append({k: np.asarray([r[k] for r in rules], dtype=float) for k in _POLICY})
    return readings, series, steps


def _paired(windows: list[dict]) -> dict | None:
    if len(windows) < 2:
        return None
    actual = np.array([w["actual"] for w in windows], dtype=float)

    def metrics(key: str) -> dict:
        difference = np.array([w[key] for w in windows]) - actual
        errors = np.abs(difference)
        return {
            "mae": round(float(errors.mean()), 3),
            "rmse": round(float(np.sqrt(np.square(difference).mean())), 3),
            "wape": round(float(errors.sum() * 100 / actual.sum()), 3) if actual.sum() else None,
        }

    base = metrics("baseline")
    changed = metrics("prediction")
    wins = 0
    for row in windows:
        diffs = [
            sum(abs(y - p) for y, p in zip(row["actual"], row[k], strict=True))
            for k in ("baseline", "prediction")
        ]
        wins += int(diffs[1] < diffs[0] - 1e-7)
    return {
        "baseline": base,
        "augmented": changed,
        "average": metrics("average"),
        "wins": wins,
        "mae_saved": round(base["mae"] - changed["mae"], 3),
        "wape_saved": round(base["wape"] - changed["wape"], 3)
        if base["wape"] is not None
        else None,
    }


def evaluate_factors(study: dict, book: FactorBook) -> list[dict]:
    """复用已校验的原试验输入、切分及基准预测。仅计算真正进入拟合的增量模型。"""
    if not study["available"]:
        return []
    samples = study["inputs"]
    horizon = study["horizon"]
    months = samples["months"]
    origins = months[_START:]
    readings, series, policy = _prepare(book, origins, horizon)
    indexes = np.asarray([_month_index(m) for m in months])
    sales = np.asarray(samples["sales"], dtype=float)
    market = np.column_stack((samples["other_sales"], samples["competitors"]))[_START:]
    own = _own_features(sales)
    designs = [
        np.column_stack((_calendar_features(own, indexes, step), market))
        for step in range(1, horizon + 1)
    ]
    result: dict[str, list[dict]] = {k: [] for k in _METHODS}
    latest = {"train_end": study["as_of"], "months": study["forecast_labels"]}
    for window in [*study["windows"], latest]:
        origin = window["train_end"]
        stop = origins.index(origin) + 1
        failures: dict[str, str] = {}
        paths: dict[str, list[float]] = {k: [] for k in _METHODS}
        features: dict[str, list[dict]] = {k: [] for k in _METHODS}
        for step, design in enumerate(designs, start=1):
            count = stop - step
            targets = sales[_START + step : _START + stop]
            columns: dict[str, list[np.ndarray]] = {k: [] for k in _KEYS}
            used: dict[str, dict] = {k: {} for k in _KEYS}
            for key, values in series.items():
                distinct = len({r[key]["month"] for r in readings[:count] if r[key]})
                column, problem = _column(values[:stop], count, distinct)
                if column is not None:
                    columns[key].append(column)
                    used[key][key] = float(column[-1])
                else:
                    failures.setdefault(key, problem)
            for field, values in policy[step - 1].items():
                column, _ = _column(values[:stop], count, count)
                if column is not None:
                    columns["policy"].append(column)
                    used["policy"][field] = float(column[-1])
            if not columns["policy"]:
                failures.setdefault("policy", "没有已公布且在训练期内有足够观测和变化的政策列")
            if failures:
                failures["combined"] = "该窗口未同时满足四项条件"
            else:
                columns["combined"] = [col for k in _KEYS for col in columns[k]]
                used["combined"] = {name: v for k in _KEYS for name, v in used[k].items()}
            for key in _METHODS:
                if key in failures:
                    continue
                x = np.column_stack((design[:stop], *columns[key]))
                paths[key].append(_ridge(x, targets))
                features[key].append(used[key])
        for key in _METHODS:
            valid = key not in failures
            record: dict = {
                "origin": origin,
                "months": window["months"],
                "reason": failures.get(key, ""),
                "prediction": checked_forecast(paths[key], horizon).tolist() if valid else [],
                "features": features[key] if valid else [],
            }
            if window is not latest:
                record.update(
                    actual=window["actual"],
                    baseline=window["predictions"]["market"],
                    average=window["predictions"]["average"],
                )
            result[key].append(record)

    # 对照口径二。用联合模型真正能预测的窗口作为所有单项完全相同的检验样本。
    common = {r["origin"] for r in result["combined"][:-1] if r["prediction"]}
    factors = []
    for key, records in result.items():
        current = records.pop()
        paired = [w for w in records if w["prediction"]]
        factors.append(
            {
                "key": key,
                "windows": records,
                "current": current,
                "folds": len(paired),
                "points": len(paired) * horizon,
                "score": _paired(paired),
                "common_score": _paired([w for w in paired if w["origin"] in common]),
            }
        )
    return factors
