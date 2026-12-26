"""仅作候选开发与旧样本回放。两组结果均不计入九期滚动检验。"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import numpy as np
import pandas as pd

from backend.repositories.experiment_repository import snapshot_digest
from scripts.audit import recommendation_study as previous
from scripts.audit import rolling_study as study
from scripts.paths import RECHECKS


def development():
    """复现开发时的五个候选。开发集全部实际销量不晚于首个正式预测起点。"""
    from backend.domain.forecasting import _predict_named
    from backend.domain.forecasting.registry import WEIGHTED

    _, frame = study.base()
    frame = frame.loc[frame.month <= pd.Timestamp(study.ORIGINS[0] + "-01")]
    origins = pd.date_range("2022-02-01", periods=8, freq="3MS").strftime("%Y-%m").tolist()
    if study.targets(origins[-1])[-1] > study.ORIGINS[0]:
        raise ValueError("开发期不得覆盖评估月份")
    forecasts = []
    for origin in origins:
        cohort, _ = study.sample(frame, origin)
        for row in cohort:
            x = np.asarray(row["values"], dtype=float)
            candidates = {
                "average": np.mean(x[-3:]),
                "weighted": np.average(x[-3:], weights=[1, 2, 3]),
                "recent": x[-3:] @ [0.1, 0.2, 0.7],
                "last": x[-1],
            }
            predictions = {k: [v] * study.HORIZON for k, v in candidates.items()}
            predictions["adjusted"] = _predict_named(x, study.HORIZON, WEIGHTED).tolist()
            forecasts.append(dict(**row, predictions=predictions, failures={}))
    rows = [r for r in study.score(frame, forecasts) if r["status"] == "paired"]
    return dict(
        origins=origins, paired=len(rows), scores=study.metrics(rows, rows[0]["predictions"])
    )


def replay(output: Path, workers: int):
    """已知旧规则表现的历史月份，独立重算五种方法，禁止并入主检验。"""
    from backend.services.algorithm_catalog import library_versions

    version, rejected, cohort = previous.cohort()
    output.mkdir(parents=True, exist_ok=True)
    tasks = [[dict(**r, origin=previous.CUTOFF)] for r in cohort]
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
        rows = [part[0] for part in pool.map(study.fit_vehicle, tasks)]
    frozen = dict(version=version, rejected=rejected, libraries=library_versions(), records=rows)
    previous.write(output / "frozen.json", frozen)
    sources, lookup = previous.observed()
    frame = pd.DataFrame.from_records(
        [
            (pd.Timestamp(m + "-01"), model, maker, value)
            for (m, model, maker), values in lookup.items()
            for value in values
        ],
        columns=["month", "vehicle", "maker", "sales"],
    )
    scored = study.score(frame, rows)
    report = dict(
        **{k: v for k, v in frozen.items() if k != "records"},
        frozen_digest=snapshot_digest(frozen),
        sources=sources,
        months=previous.MONTHS,
        records=scored,
        summary=study.summarize(scored),
    )
    previous.write(output / "replay.json", report)
    return report["summary"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=RECHECKS / "known_months")
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    parser.add_argument(
        "--replay", action="store_true", help="重新拟合并回看已知的 2026 年 6 至 8 月"
    )
    args = parser.parse_args()
    print(replay(args.output, args.workers) if args.replay else development())
