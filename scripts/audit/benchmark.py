"""复现实验。只用教师历史拟合，网页销量始终在训练外按月评价。"""

import argparse
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import numpy as np

from backend.verification.audit import BUNDLE, check_source, load_json
from backend.domain.forecasting import _metrics
from backend.domain.history_clean import clean_month
from backend.collection.oweidata import save_json
from scripts.paths import RECHECKS
from scripts.snapshot import isolated_snapshot


def run(out):
    from backend.services.experiment_service import run_compare_models

    out.mkdir(parents=True, exist_ok=True)
    obj = run_compare_models("Model Y", 5, "新能源汽车")
    assert obj["history_labels"][-1] == "2026-05"
    # 评估数据严禁送回模型选择或再拟合
    holdout = []
    for month in obj["forecast_labels"]:
        s = load_json(BUNDLE / (month + ".json"))
        check_source(s, month)
        hits = [
            r
            for r in clean_month(s["rows"])
            if r[2] == "Model Y" and r[4] == "特斯拉中国"
        ]
        if len(hits) != 1:
            raise ValueError(f"{month} Model Y 不唯一，拒绝自动评价")
        holdout.append(hits[0][3])
    obj["external_observations"] = holdout
    for model in obj["results"]:
        if model["forecast"]:
            model["external"] = _metrics(
                np.array(holdout, float), np.array(model["forecast"], float)
            )
    obj["libraries"] = {}
    for package in [
        "pandas",
        "numpy",
        "scikit-learn",
        "statsmodels",
        "xgboost",
        "xgboost-cpu",
        "playwright",
    ]:
        try:
            obj["libraries"][package] = version(package)
        except PackageNotFoundError:
            pass
    save_json(out / "benchmark.json", obj)
    print(obj["best_by_rmse"], holdout)
    print(
        [
            (r["algorithm"], r["status"], r["rmse"], r.get("external", {}).get("rmse"))
            for r in obj["results"]
        ]
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=RECHECKS / "benchmark")
    args = parser.parse_args()
    with isolated_snapshot():
        run(args.output)
