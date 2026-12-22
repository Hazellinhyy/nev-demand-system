"""复现实验。只用教师历史拟合，网页销量始终在训练外按月评价。"""

from importlib.metadata import PackageNotFoundError, version

import numpy as np

from backend import main
from backend.audit import BUNDLE, check_source, load_json
from backend.history_clean import clean_month
from backend.oweidata import save_json


def run():
    obj = main.compare_models("Model Y", 5, "新能源汽车")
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
            model["external"] = main._metrics(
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
    save_json(BUNDLE.parent / "benchmark.json", obj)
    print(obj["best_by_rmse"], holdout)
    print(
        [
            (r["algorithm"], r["status"], r["rmse"], r.get("external", {}).get("rmse"))
            for r in obj["results"]
        ]
    )


if __name__ == "__main__":
    run()
