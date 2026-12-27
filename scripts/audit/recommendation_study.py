"""固定 2026-05 截止日的全样本三步选模审计。先封存预测，再读取公开榜单。"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.paths import RECHECKS

CUTOFF = "2026-05"
MONTHS = ("2026-06", "2026-07", "2026-08")
METHODS = ("selected", "seasonal", "average")


def cohort():
    from backend.domain.forecasting import extract_last_contiguous_series
    from backend.services import market_service as market

    snap = market.BASELINE
    if not market.is_using_teacher() or snap.cutoff.strftime("%Y-%m") != CUTOFF:
        raise ValueError("本实验要求原始基准销量版本和 2026-05 截止月")
    frame = market.filtered_sales("新能源汽车", snap)
    ambiguous, _ = market.vehicle_identity(frame)
    rejected = Counter()
    eligible = []
    for name, rows in frame.groupby("vehicle", sort=True):
        if name in ambiguous:
            rejected["ambiguous"] += 1
            continue
        history = extract_last_contiguous_series(rows)
        if history.index[-1] != snap.cutoff:
            rejected["stale"] += 1
            continue
        # 相同三折选模。要求首折至少八个月，季节基线在最终起点至少有完整一年。
        if len(history) < 8 + 3 * len(MONTHS):
            rejected["short"] += 1
            continue
        eligible.append(
            {
                "vehicle": name,
                "maker": str(rows.sort_values("month").maker.iloc[-1]),
                "values": history.astype(int).tolist(),
                "months": pd.DatetimeIndex(history.index).strftime("%Y-%m").tolist(),
            }
        )
    return snap.metadata(), dict(rejected), eligible


def fit_one(record):
    from backend.repositories.experiment_repository import snapshot_digest
    from backend.services.model_recommendation import forecast_at_origin

    digest = snapshot_digest(record)
    result = forecast_at_origin(
        tuple(record["values"]), record["months"], len(MONTHS), digest, legacy=True
    )
    return {
        "vehicle": record["vehicle"],
        "maker": record["maker"],
        "input_digest": digest,
        **result,
    }


def observed():
    from backend.domain.history_clean import clean_month
    from backend.verification.audit import BUNDLE, check_source, load_json

    rows = defaultdict(list)
    sources = {}
    for month in MONTHS:
        snap = load_json(BUNDLE / (month + ".json"))
        check_source(snap, month)
        sources[month] = snap["sha256"]
        for row in clean_month(snap["rows"]):
            rows[(month, row[2], row[4])].append(row[3])
    return sources, rows


def attach_outcomes(records, rows):
    from backend.services.model_recommendation import paired_scores

    output = []
    for record in records:
        observations = [
            rows.get((month, record["vehicle"], record["maker"]), []) for month in MONTHS
        ]
        actual = [int(values[0]) if len(values) == 1 else None for values in observations]
        status = "paired"
        if not record["predictions"]:
            status = "unavailable"
        matched = [v for v in actual if v is not None]
        if status == "paired" and len(matched) != len(MONTHS):
            status = "unmatched"
        metrics = paired_scores(record["predictions"], matched) if status == "paired" else None
        output.append({**record, "actual": actual, "status": status, "metrics": metrics})
    return output


def summarize(records):
    from backend.services.model_recommendation import paired_scores

    matches = [r for r in records if r["status"] == "paired"]
    if not matches:
        raise ValueError("没有三个检验月均唯一匹配的配对车系")
    actual = [n for row in matches for n in row["actual"]]
    estimates = {k: [n for row in matches for n in row["predictions"][k]] for k in METHODS}
    errors = {
        k: np.abs(np.array(v) - actual).reshape(len(matches), -1) for k, v in estimates.items()
    }
    pooled = paired_scores(estimates, actual)
    for key, err in errors.items():
        pooled[key]["wape"] = (
            round(float(err.sum()) * 100 / sum(actual), 3) if sum(actual) else None
        )
        pooled[key]["median_vehicle_mae"] = round(float(np.median(err.mean(axis=1))), 3)
    contrasts = {}
    for k in METHODS[1:]:
        delta = errors["selected"].mean(axis=1) - errors[k].mean(axis=1)
        tied = np.isclose(delta, 0, atol=1e-8, rtol=0)
        contrasts[k] = {
            "win": int(((delta < 0) & ~tied).sum()),
            "tie": int(tied.sum()),
            "loss": int(((delta > 0) & ~tied).sum()),
        }
    return {
        "counts": dict(Counter(row["status"] for row in records)),
        "n_points": len(actual),
        "algorithms": dict(Counter(row["algorithm"] for row in matches)),
        "pooled": pooled,
        "by_vehicle_mae": contrasts,
    }


def write(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def verify_archive():
    """只复核固定档案、独立重算实绩和误差。无需重新拟合或安装 XGBoost。"""
    from backend.domain.may_reconcile import ALIASES
    from backend.repositories.experiment_repository import snapshot_digest
    from backend.services.recommendation_study import read_study

    doc = json.loads(read_study())
    metadata, rejected, sample = cohort()
    if rejected != doc["rejected"] or any(
        metadata[key] != doc["version"][key] for key in ("base_file_digest", "specs_file_digest")
    ):
        raise ValueError("当前基准输入或入组条件与档案不符")
    frozen = {
        k: v for k, v in doc.items() if k not in {"frozen_digest", "records", "summary", "sources"}
    }
    forecasts = []
    for record, row in zip(sample, doc["records"], strict=True):
        if snapshot_digest(record) != row["input_digest"]:
            raise ValueError(f"{record['vehicle']} 的训练输入已变化")
        forecasts.append({k: v for k, v in row.items() if k not in {"actual", "status", "metrics"}})
    if snapshot_digest({**frozen, "forecasts": forecasts}) != doc["frozen_digest"]:
        raise ValueError("封存预测的摘要不符")
    sources, rows = observed()
    replay = attach_outcomes(forecasts, rows)
    summary = summarize(replay)
    if sources != doc["sources"] or replay != doc["records"] or summary != doc["summary"]:
        raise ValueError("实绩、逐车误差或合并误差与档案不符")
    # 补充敏感性分析，排除五月对照表两个方向的别名、同销量并列更正的车系。
    revised = (
        set(ALIASES)
        | set(ALIASES.values())
        | {("大众ID.7 VIZZION", "一汽-大众"), ("比亚迪e2", "比亚迪")}
    )
    stable = [r for r in replay if (r["vehicle"], r["maker"]) not in revised]
    return {
        "frozen_digest": doc["frozen_digest"],
        "summary": summary,
        "without_may_changes": summarize(stable),
    }


def run(out: Path, workers: int):
    from backend.domain.forecasting.registry import LEGACY_NAMES, compare_parameters
    from backend.repositories.experiment_repository import snapshot_digest
    from backend.services.algorithm_catalog import library_versions

    metadata, rejected, eligible = cohort()
    print(len(eligible), "eligible", rejected, flush=True)
    out.mkdir(exist_ok=True, parents=True)
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
        records = []
        for result in pool.map(fit_one, eligible):
            records.append(result)
            if len(records) % 10 == 0:
                print("冻结预测", len(records), flush=True)
    frozen = {
        "cutoff": CUTOFF,
        "test_months": MONTHS,
        "version": metadata,
        "rejected": rejected,
        "libraries": library_versions(),
        "parameters": {k: v for k, v in compare_parameters().items() if k in LEGACY_NAMES},
        "forecasts": records,
    }
    write(out / "frozen.json", frozen)
    sources, rows = observed()
    scored = attach_outcomes(records, rows)
    summary = summarize(scored)
    report = {
        **{k: v for k, v in frozen.items() if k != "forecasts"},
        "frozen_digest": snapshot_digest(frozen),
        "sources": sources,
        "summary": summary,
        "records": scored,
    }
    write(out / "study.json", report)
    print(summary, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=RECHECKS / "recommendation_study")
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=2)
    parser.add_argument(
        "--verify",
        action="store_true",
        help="核对归档输入并复算实绩和敏感性分析，不重新拟合或写文件",
    )
    args = parser.parse_args()
    if args.verify:
        print(json.dumps(verify_archive(), ensure_ascii=False, indent=2))
    else:
        run(args.output, args.workers)
