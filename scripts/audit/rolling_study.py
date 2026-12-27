"""多起点评估。先将各起点的输入、规则和预测封存，再按车系与厂商匹配实绩。"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import numpy as np
import pandas as pd

from backend.repositories.experiment_repository import snapshot_digest
from scripts.audit.recommendation_study import write
from scripts.paths import RECHECKS

HORIZON = 3
ORIGINS = tuple(pd.date_range("2024-02-01", periods=9, freq="3MS").strftime("%Y-%m"))
METHODS = ("stable", "legacy", "weighted", "average", "seasonal")


def base():
    from backend.services import market_service as m

    snap = m.BASELINE
    if not m.is_using_teacher() or snap.cutoff.strftime("%Y-%m") != "2026-05":
        raise ValueError("多起点检验仅使用随包 2026-05 基准版本")
    return snap.metadata(), m.filtered_sales("新能源汽车", snap)


def sample(frame, origin):
    from backend.domain.forecasting import extract_last_contiguous_series
    from backend.services.market_service import vehicle_identity

    cutoff = pd.Timestamp(origin + "-01")
    past = frame.loc[frame.month <= cutoff]
    ambiguous, _ = vehicle_identity(past)
    excluded = Counter()
    rows = []
    for vehicle, history in past.groupby("vehicle", sort=True):
        if vehicle in ambiguous:
            excluded["ambiguous"] += 1
        elif history.month.max() != cutoff:
            excluded["stale"] += 1
        else:
            series = extract_last_contiguous_series(history)
            if len(series) < 8 + 3 * HORIZON:
                excluded["short"] += 1
                continue
            rows.append(
                dict(
                    vehicle=vehicle,
                    maker=history.sort_values("month").iloc[-1].maker,
                    origin=origin,
                    months=pd.DatetimeIndex(series.index).strftime("%Y-%m").tolist(),
                    values=series.astype(int).tolist(),
                )
            )
    return rows, dict(excluded)


def fit_vehicle(records):
    from backend.domain.forecasting.registry import WEIGHTED
    from backend.services.model_recommendation import _fit, select_period

    output = []
    for r in records:
        values = tuple(r["values"])
        # 单车历史前缀相同时允许复用同折的拟合值，缓存键同时含算法、完整训练数据与步数。
        digest = "rolling-study:" + r["vehicle"]
        current = select_period(values, r["months"], HORIZON, digest)
        old = select_period(values, r["months"], HORIZON, digest, legacy=True)
        models = {
            "stable": current["recommended_algorithm"],
            "legacy": old["best_algorithm"],
            "weighted": WEIGHTED,
            "average": "移动平均",
            "seasonal": "季节性朴素",
        }
        forecasts = {}
        errors = {}
        for method, name in models.items():
            try:
                if not name:
                    errors[method] = "无可用模型"
                    continue
                predicted, failed = _fit(digest, name, values, HORIZON)
                if failed:
                    errors[method] = "未收敛"
                else:
                    forecasts[method] = list(predicted)
            except Exception as exc:
                errors[method] = type(exc).__name__
        output.append(
            dict(
                origin=r["origin"],
                vehicle=r["vehicle"],
                maker=r["maker"],
                input_digest=snapshot_digest(r),
                train_months=len(values),
                choice=models["stable"],
                legacy=models["legacy"],
                winner=current["best_algorithm"],
                metric=current["metric"],
                predictions=forecasts,
                failures=errors,
            )
        )
    return output


def tasks(frame):
    groups = defaultdict(list)
    excluded = {}
    for origin in ORIGINS:
        rows, excluded[origin] = sample(frame, origin)
        for row in rows:
            groups[row["vehicle"]].append(row)
    return groups, excluded


def order(rows):
    return sorted(rows, key=lambda r: (r["origin"], r["vehicle"]))


def freeze(out: Path, workers: int):
    from backend.domain.forecasting.registry import compare_parameters
    from backend.services.algorithm_catalog import library_versions

    meta, frame = base()
    groups, excluded = tasks(frame)
    print(len(groups), "车系", sum(map(len, groups.values())), "次预测", flush=True)
    predictions = []
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
        for i, part in enumerate(pool.map(fit_vehicle, groups.values()), 1):
            predictions.extend(part)
            if i % 20 == 0:
                print(i, len(predictions), "已完成", flush=True)
    frozen = dict(
        version=meta,
        origins=ORIGINS,
        horizon=HORIZON,
        rejected=excluded,
        libraries=library_versions(),
        parameters=compare_parameters(),
        rule="每折严格胜出且合并误差降幅达到 10%，否则采用季节修正加权均值",
        records=order(predictions),
    )
    write(out / "frozen.json", frozen)
    return frozen


def targets(origin):
    months = pd.date_range(origin + "-01", periods=HORIZON + 1, freq="MS")
    return months.strftime("%Y-%m").tolist()[1:]


def score(frame, records):
    lookup = defaultdict(list)
    for row in frame.itertuples():
        lookup[(row.month.strftime("%Y-%m"), row.vehicle, row.maker)].append(int(row.sales))
    out = []
    for r in records:
        matches = [lookup.get((m, r["vehicle"], r["maker"]), []) for m in targets(r["origin"])]
        actual = [x[0] if len(x) == 1 else None for x in matches]
        status = "missing" if None in actual else ("failed" if r["failures"] else "paired")
        out.append({**r, "actual": actual, "status": status})
    return out


def metrics(rows, methods):
    from backend.domain.forecasting import _metrics

    if not rows:
        return {}
    actual = np.array([r["actual"] for r in rows], dtype=float)
    result = {}
    for k in methods:
        values = np.array([r["predictions"][k] for r in rows])
        err = np.abs(values - actual)
        result[k] = {
            **_metrics(actual.ravel(), values.ravel()),
            "wape": round(float(err.sum() / actual.sum()) * 100, 3) if actual.sum() else None,
        }
    return result


def summarize(rows):
    paired = [r for r in rows if r["status"] == "paired"]
    deployable = [
        r
        for r in rows
        if None not in r["actual"] and all(k in r["predictions"] for k in ("stable", "average"))
    ]

    def mae(row, k):
        return (
            sum(abs(p - a) for p, a in zip(row["predictions"][k], row["actual"], strict=True))
            / HORIZON
        )

    diffs = [mae(r, "stable") - mae(r, "average") for r in paired]
    return dict(
        eligible=len(rows),
        paired=len(paired),
        vehicles=len({r["vehicle"] for r in paired}),
        missing=sum(r["status"] == "missing" for r in rows),
        failed=sum(r["status"] == "failed" for r in rows),
        choices=dict(Counter(r["choice"] for r in paired)),
        points=len(paired) * HORIZON,
        scores=metrics(paired, METHODS),
        wins=sum(v < -1e-8 for v in diffs),
        losses=sum(v > 1e-8 for v in diffs),
        covered=len(deployable),
        without_legacy=metrics(deployable, ("stable", "average")),
    )


def evaluate(frozen):
    _, frame = base()
    rows = score(frame, frozen["records"])
    return {
        **frozen,
        "frozen_digest": snapshot_digest(frozen),
        "records": rows,
        "windows": [
            {"origin": o, "months": targets(o), **summarize([r for r in rows if r["origin"] == o])}
            for o in ORIGINS
        ],
        "summary": summarize(rows),
    }


def verify():
    from backend.services.recommendation_study import read_rolling_study

    report = json.loads(read_rolling_study())
    meta, frame = base()
    groups, excluded = tasks(frame)
    expected = order([r for seq in groups.values() for r in seq])
    if (
        any(report["version"][k] != meta[k] for k in ("base_file_digest", "specs_file_digest"))
        or report["rejected"] != excluded
    ):
        raise ValueError("数据版本或排除项不符")
    if report["origins"] != list(ORIGINS) or report["horizon"] != HORIZON:
        raise ValueError("时间切分不同")
    frozen = {
        k: v
        for k, v in report.items()
        if k not in ("windows", "summary", "frozen_digest", "records")
    }
    rows = []
    for x, r in zip(expected, report["records"], strict=True):
        if snapshot_digest(x) != r["input_digest"] or any(
            r[k] != x[k] for k in ("vehicle", "maker", "origin")
        ):
            raise ValueError("训练序列不符")
        rows.append({k: v for k, v in r.items() if k not in ("actual", "status")})
    recovered = evaluate({**frozen, "records": rows})
    if recovered != report:
        raise ValueError("预测、逐月配对或分数与档案不一致")
    return report["summary"]


def run(out, workers):
    out.mkdir(parents=True, exist_ok=True)
    frozen = freeze(out, workers)
    report = evaluate(frozen)
    path = out / "rolling.json"
    write(path, report)
    print(hashlib.sha256(path.read_bytes()).hexdigest(), report["summary"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=RECHECKS / "rolling_study")
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        print(verify())
    else:
        run(args.output, args.workers)
