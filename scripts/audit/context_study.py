"""重建随包市场快照，在同一组实绩上比较不同输入。只向标准输出写 JSON。"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict

from scripts.snapshot import isolated_snapshot


def summarize(records: list[dict], horizon: int) -> dict:
    eligible = [r for r in records if r["available"]]
    # 以所有可评车系为同一分母。某折无法用报价时，按事先约定回退到市场模型。
    scores = defaultdict(lambda: {"error": 0.0, "squared": 0.0, "wins": 0, "ties": 0})
    count = total = priced = 0
    for row in eligible:
        by_vehicle = defaultdict(float)
        for window in row["windows"]:
            actual = window["actual"]
            count += len(actual)
            total += sum(actual)
            priced += int(window["price_used"])
            for key, pred in window["predictions"].items():
                diffs = [y - p for y, p in zip(actual, pred, strict=True)]
                absolute = sum(map(abs, diffs))
                scores[key]["error"] += absolute
                scores[key]["squared"] += sum(x * x for x in diffs)
                by_vehicle[key] += absolute
        for key, value in by_vehicle.items():
            scores[key]["wins"] += int(value < by_vehicle["sales"] - 1e-7)
            scores[key]["ties"] += int(abs(value - by_vehicle["sales"]) <= 1e-7)
    return {
        "horizon": horizon,
        "eligible": len(eligible),
        "short": len(records) - len(eligible),
        "points": count,
        "actual_sum": total,
        "price_folds": priced,
        "folds": sum(r["folds"] for r in eligible),
        "scores": {
            key: {
                "mae": round(s["error"] / count, 3),
                "rmse": round(math.sqrt(s["squared"] / count), 3),
                "wape": round(100 * s["error"] / total, 3) if total else None,
                "wins_vs_sales": s["wins"],
                "ties_vs_sales": s["ties"],
            }
            for key, s in scores.items()
        },
    }


def run(version: str, vehicle: str | None) -> dict:
    with isolated_snapshot(version):
        from backend.services import market_service as market
        from backend.services.context_study import compare_context, with_publications
        from backend.services.market_context import build_context

        snapshot = market.current_snapshot()
        energy = "新能源汽车"
        frame = market.filtered_sales(energy, snapshot)
        ambiguous, _ = market.vehicle_identity(frame)
        active = set(frame.loc[frame.month.eq(snapshot.cutoff), "vehicle"])
        chosen = sorted(active - ambiguous) if not vehicle else [vehicle]
        inputs = [build_context(name, energy, snapshot) for name in chosen]
        result = []
        for horizon in (1, 3, 6, 12):
            records = [compare_context(sample, horizon, energy, snapshot) for sample in inputs]
            result.append(with_publications(records[0]) if vehicle else summarize(records, horizon))
        return {
            "version": version,
            "version_digest": snapshot.version_digest,
            "cutoff": f"{snapshot.cutoff:%Y-%m}",
            "energy": energy,
            "active": len(active),
            "excluded": sorted(active & ambiguous),
            "cohort": chosen,
            "results": result,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", choices=("baseline", "extended"), default="extended")
    parser.add_argument("--vehicle", help="只重算指定车系，并输出该车四个周期的输入和逐折预测")
    args = parser.parse_args()
    print(
        json.dumps(run(args.version, args.vehicle), ensure_ascii=False, allow_nan=False, indent=2)
    )
