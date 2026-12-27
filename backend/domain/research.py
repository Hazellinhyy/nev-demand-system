"""隔离的回顾性研究模式。不改变 /api/forecast 或 /api/compare 的算法与切分。"""

from __future__ import annotations

from collections.abc import Callable
from math import cos, pi, sin, sqrt
from statistics import mean
from typing import TypedDict

import numpy as np

from .teacher_books import month_at


class AlgorithmSpec(TypedDict):
    name: str
    kind: str
    family: str
    parameters: dict[str, object]
    min_train_months: int
    dependencies: list[str]


STAGES = ("上月值", "上年同月", "近三月均值", "销量回归", "特征修正")
POWER = ("上月值", "上年同月", "近三月均值", "近十二月阻尼趋势")
RESEARCH_ALGORITHMS: list[AlgorithmSpec] = [
    AlgorithmSpec(
        name="两阶段滚动回测",
        kind="rolling",
        family="动态回归",
        parameters=dict(initial=18, horizons=[1, 3, 6], ridge=1.0, gate=0.25, season=12),
        min_train_months=18,
        dependencies=["numpy"],
    ),
    AlgorithmSpec(
        name="全国装车量基准",
        kind="battery",
        family="趋势与季节基准",
        parameters=dict(initial=24, horizons=[1, 3, 6], damping=0.8, season=12),
        min_train_months=24,
        dependencies=["numpy"],
    ),
]


def score(rows: list[dict], column: str) -> dict:
    pairs = [
        (r["actual"], r[column], r.get("scale"))
        for r in rows
        if r.get("actual") is not None and r.get(column) is not None
    ]
    if not pairs:
        return {"count": 0}
    diff = [p - a for a, p, _ in pairs]
    ae = list(map(abs, diff))
    denom = sum(abs(a) for a, _, _ in pairs)
    smape = mean(2 * abs(p - a) / (abs(a) + abs(p)) if a or p else 0.0 for a, p, _ in pairs)
    mase = mean(abs(p - a) / s for a, p, s in pairs) if all(s for _, _, s in pairs) else None
    wape = sum(ae) / denom if denom else None
    return dict(
        count=len(pairs),
        mae=mean(ae),
        rmse=sqrt(mean(x * x for x in diff)),
        bias=mean(diff),
        smape=smape,
        wape=wape,
        mase=mase,
        composite=(wape + smape + 0.2 * mase if wape is not None and mase is not None else None),
    )


def _basic(values: list[float], steps: int) -> list[list[float]]:
    return [[values[-1]] * steps, values[-12:][:steps], [mean(values[-3:])] * steps]


def _features(events: list[dict], origin: str, target: str) -> list[float]:
    # 发布时间不可晚于预测起点。快照取当时最新信号，上市信号只保留一个月。
    visible = {}
    for e in events:
        m = e["available"]
        if m > origin or m >= target or e["month"] > origin:
            continue
        if e["kind"] == "launch_refit_event" and m != month_at(target, -1):
            continue
        prev = visible.get(e["kind"])
        if not prev or m >= prev["available"]:
            visible[e["kind"]] = e
    return [
        visible[k]["value"] if k in visible else 0.0
        for k in (
            "launch_refit_event",
            "price_level_median_wan",
            "attention_score",
            "review_signal",
            "policy",
        )
    ]


def _car_paths(
    values: list[float], months: list[str], events: list[dict], steps: int, gate: float
) -> list[list[float]]:
    """先估历史条件均值，再对训练残差做有界的外生变量修正。"""
    div = max(mean(values), 1.0)
    y = np.asarray(values, dtype=float) / div

    def base(hist: list | np.ndarray, m: str) -> list[float]:
        a = int(m[-2:]) * pi / 6
        return [1.0, hist[-1], np.mean(hist[-3:]), hist[-12], sin(a), cos(a)]

    def ridge(x: np.ndarray, target: np.ndarray, bias: bool = False) -> np.ndarray:
        p = np.eye(x.shape[1])
        if bias:
            p[0, 0] = 0.0
        return np.linalg.solve(x.T @ x + p, x.T @ target)

    x = np.array([base(y[:i], months[i]) for i in range(12, len(y))])
    b = ridge(x, y[12:], True)
    factor = np.array([1.0, 10.0, 1.0, 1.0, 1.0])
    z = (
        np.asarray([_features(events, months[i - 1], months[i]) for i in range(12, len(y))])
        / factor
    )
    c = ridge(z, y[12:] - x @ b)
    p1, p2 = list(y), list(y)
    for step in range(1, steps + 1):
        m = month_at(months[-1], step)
        u = np.asarray(_features(events, months[-1], m)) / factor
        p1.append(max(0.0, float(b @ base(p1, m))))
        p2.append(max(0.0, float(b @ base(p2, m) + gate * (c @ u))))
    return _basic(values, steps) + [[float(v * div) for v in p[-steps:]] for p in (p1, p2)]


def _power_paths(values: list[float], steps: int) -> list[list[float]]:
    slope = float(np.polyfit(np.arange(12), values[-12:], 1)[0])
    trend = [max(0.0, values[-1] + slope * sum(0.8**j for j in range(i + 1))) for i in range(steps)]
    return _basic(values, steps) + [trend]


def _validate(
    values: list[float],
    months: list[str],
    start: int,
    names: tuple[str, ...],
    predict: Callable[[int, int], list[list[float]]],
) -> tuple[list[dict], list[dict]]:
    details = []
    for i in range(start, len(values)):
        scale = mean(abs(values[t] - values[t - 12]) for t in range(12, i))
        paths = predict(i, 6)
        for h in (1, 3, 6):
            if i + h > len(values):
                continue
            for j in range(h):
                details.append(
                    dict(
                        origin=months[i - 1],
                        horizon=h,
                        step=j + 1,
                        month=months[i + j],
                        actual=values[i + j],
                        scale=scale,
                        **{name: path[j] for name, path in zip(names, paths)},
                    )
                )
    scores = []
    for h in (0, 1, 3, 6):
        group = [r for r in details if not h or r["horizon"] == h]
        for name in names:
            scores.append(dict(name=name, horizon=h, **score(group, name)))
    return details, scores


def rolling_analysis(data: dict) -> dict:
    book = data["book"]
    rows = book["rows"]
    history = rows[: book["count"]]
    n = len(history)
    months = [r["month"] for r in history]
    y = [r["actual"] for r in history]
    gate = data["gate"]

    def paths(i: int, h: int) -> list[list[float]]:
        return _car_paths(y[:i], months[:i], data["events"], h, gate)

    details, scores = _validate(y, months, 18, STAGES, paths)
    forecast = paths(n, len(rows) - n)
    singles = {r["month"]: r for r in details if r["horizon"] == 1}
    series = []
    for i, r in enumerate(rows):
        m = r["month"]
        check = data["checks"][i]
        point = singles.get(m, {})
        a, b = (
            (point.get(STAGES[-2]), point.get(STAGES[-1]))
            if i < n
            else (forecast[-2][i - n], forecast[-1][i - n])
        )
        series.append(
            dict(
                month=m,
                actual=r["actual"] if i < n else check["observed"],
                teacher_one=r["one"] if i >= 18 else None,
                teacher_two=r["two"] if i >= 18 else None,
                stage_one=a,
                stage_two=b,
                source=check["status"],
                future=i >= n,
            )
        )
    later = [
        dict(name=label, **score(series[n:], key))
        for key, label in (
            ("teacher_one", "对照销量预测"),
            ("teacher_two", "对照修正预测"),
            ("stage_one", STAGES[-2]),
            ("stage_two", STAGES[-1]),
        )
    ]
    return dict(
        vehicle=book["vehicle"],
        energy_type="新能源汽车",
        as_of=months[-1],
        horizon=len(rows) - n,
        algorithm=RESEARCH_ALGORITHMS[0]["name"],
        parameters=dict(RESEARCH_ALGORITHMS[0]["parameters"], gate=gate),
        train_start=months[0],
        train_end=months[17],
        test_start=months[18],
        test_end=months[-1],
        metrics={k: v for k, v in scores[4].items() if k not in ("name", "horizon")},
        details=details,
        scores=scores,
        series=series,
        later=later,
        reference=book["reference"],
        events=data["events"],
        checks=data["checks"],
        protocol="按观测月扩展训练，1/3/6 月完整路径逐步计分。外部特征滞后，缺少快照不修正。对照预测单独展示，销量回归和特征修正使用独立拟合的岭回归。销量是需求近似值，四车样本不能代表全国。",
    )


def _scenario(structure: dict, capacity: dict, change: float) -> float | None:
    demand = []
    for kind in ("bev", "phev", "erev"):
        sales, kwh = structure.get(kind), capacity.get(kind + "_kwh")
        if sales is None or kwh is None:
            return None
        demand.append(sales * kwh)
    # 销量单位为万辆，容量为 kWh/辆，换算得到 GWh。
    return sum(demand) / 100 * (1 + change / 100)


def battery_conflict(row: dict) -> bool:
    return any("battery." in issue for issue in row.get("issues", []))


def battery_cutoffs(rows: list[dict], information_date: str | None = None) -> list[str]:
    """月报可能错开发布。只开放连续、有数值且无装车冲突的月份。"""
    valid = []
    for i, row in enumerate(rows):
        if (
            row["month"] != month_at(rows[0]["month"], i)
            or row["battery"].get("total") is None
            or battery_conflict(row)
            or (information_date and row["available"] > information_date)
        ):
            break
        if i >= 29:
            valid.append(row["month"])
    return valid


def usable_scenario(row: dict, information_date: str | None = None) -> bool:
    # 旧实验的冻结输入没有分项可用日期，重跑时保留历史计算口径。
    if information_date and "scenario_available" in row:
        available = row["scenario_available"]
        if not available or available > information_date:
            return False
    return not any("structure." in issue or "capacity." in issue for issue in row["issues"])


def battery_analysis(data: dict) -> dict:
    rows = data["months"]
    cutoff = data["cutoff"]
    information_date = data.get("information_date")
    separate_dates = all("scenario_available" in r for r in rows)
    hist = [r for r in rows if r["month"] <= cutoff]
    months = [r["month"] for r in hist]
    y = [r["battery"].get("total") for r in hist]
    if (
        len(y) < 30
        or None in y
        or months[-1] != cutoff
        or any(m != month_at(months[0], i) for i, m in enumerate(months))
    ):
        raise ValueError("需连续至少30个月装车量，存在缺月或截止月不可用")
    details, scores = _validate(y, months, 24, POWER, lambda i, h: _power_paths(y[:i], h))
    h = data["horizon"]
    paths = _power_paths(y, h)
    method = data["method"]
    series = []
    by_month = {r["month"]: r for r in rows}
    fixed = next(
        (
            r
            for r in reversed(hist)
            if usable_scenario(r, information_date)
            and _scenario(r["structure"], r["capacity"], 0) is not None
        ),
        None,
    )
    for i in range(len(hist) + h):
        m = month_at(months[0], i)
        r = by_month.get(m, {})
        future = i >= len(hist)
        scenario = fixed if future else (r if usable_scenario(r, information_date) else None)
        if scenario and separate_dates and not scenario.get("scenario_available"):
            scenario = None
        series.append(
            dict(
                month=m,
                actual=None if battery_conflict(r) else r.get("battery", {}).get("total"),
                future=future,
                forecast=paths[method][i - len(hist)] if future else None,
                passenger_gwh=_scenario(
                    scenario["structure"],
                    scenario["capacity"],
                    data["change"] if future else 0.0,
                )
                if scenario
                else None,
                basis=scenario["month"] if scenario else None,
                **{key: pred[i - len(hist)] if future else None for key, pred in zip(POWER, paths)},
            )
        )
    later = [dict(name=name, **score(series[len(hist) :], name)) for name in POWER]
    return dict(
        vehicle="全国动力电池",
        as_of=cutoff,
        horizon=h,
        energy_type="新能源汽车",
        algorithm=RESEARCH_ALGORITHMS[1]["name"],
        parameters=dict(
            RESEARCH_ALGORITHMS[1]["parameters"],
            method=POWER[method],
            change_pct=data["change"],
            information_date=information_date,
            capacity_basis=fixed["month"] if fixed else None,
            **(
                {"scenario_available": fixed.get("scenario_available") if fixed else None}
                if separate_dates
                else {}
            ),
        ),
        train_start=months[0],
        train_end=months[23],
        test_start=months[24],
        test_end=cutoff,
        metrics={k: v for k, v in scores[method].items() if k not in ("name", "horizon")},
        series=series,
        scores=scores,
        details=details,
        later=later,
        vehicles=data["vehicles"],
        protocol="全国装车量按观测月滚动验证。"
        + (
            "信息日分别限制装车量训练范围、乘用车结构和容量的可用月份。后到实绩仅用于事后核验。"
            if separate_dates
            else "信息日仅限制最终训练范围，"
        )
        + "未知发布日期按次月末推定。各历史起点未模拟实时发布时滞。乘用车情景固定截至当期最近的完整批发结构与容量，单独施加销量变动。四车区间缺少配置份额，不能替代全国装车量。",
    )
