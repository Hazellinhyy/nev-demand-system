"""对截止月有实绩、身份唯一的全部新能源车系进行固定协议的逐折配对回测。"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from math import sqrt

from scripts.snapshot import isolated_snapshot


def _scores(windows: list[dict]) -> dict:
    """分子、分母先跨车系相加，不平均各车百分数。"""
    count = sum(len(w["actual"]) for w in windows)
    actual = sum(sum(w["actual"]) for w in windows)
    result: dict = {
        "windows": len(windows),
        "points": count,
        "actual": actual,
        "scores": {},
    }
    if not count:
        return result
    for method in ("average", "baseline", "prediction"):
        errors = [abs(p - y) for w in windows for p, y in zip(w[method], w["actual"], strict=True)]
        result["scores"][method] = {
            "mae": round(sum(errors) / count, 3),
            "rmse": round(sqrt(sum(t * t for t in errors) / count), 3),
            "wape": round(100 * sum(errors) / actual, 3) if actual else None,
        }
    return result


def summarize(rows: list[tuple[str, dict]]) -> dict:
    """仅计入至少两折的车系。单列各预测起点，便于辨认跨车系共享的时间冲击。"""
    pairs = [(name, r) for name, r in rows if r["score"] is not None]
    windows = [w for _, r in pairs for w in r["windows"] if w["prediction"]]
    groups = defaultdict(list)
    for w in windows:
        groups[w["origin"]].append(w)
    result = _scores(windows)
    result["vehicles"] = len(pairs)
    result["by_origin"] = {k: _scores(v) for k, v in sorted(groups.items())}
    if not windows:
        return result
    result["vehicle_mae_saved"] = {name: r["score"]["mae_saved"] for name, r in pairs}
    result["wins"] = sum(v > 0 for v in result["vehicle_mae_saved"].values())
    result["ties"] = sum(v == 0 for v in result["vehicle_mae_saved"].values())
    return result


def common_sample(records: list[tuple[str, list[dict]]], key: str) -> dict:
    rows = []
    for name, items in records:
        joint = next(r for r in items if r["key"] == "combined")
        origins = {w["origin"] for w in joint["windows"] if w["prediction"]}
        row = next(r for r in items if r["key"] == key)
        windows = [w for w in row["windows"] if w["origin"] in origins]
        rows.append((name, {**row, "score": row["common_score"], "windows": windows}))
    return summarize(rows)


def run(version: str) -> dict:
    with isolated_snapshot(version):
        from backend.domain.forecasting.factor_study import evaluate_factors
        from backend.services import market_service as market
        from backend.services.charging import charging_summary
        from backend.services.context_study import compare_context
        from backend.services.factor_sources import factor_book
        from backend.services.market_context import build_context

        snap = market.current_snapshot()
        cutoff = snap.cutoff.strftime("%Y-%m")
        book, meta = factor_book(cutoff, charging_summary()["items"])
        if meta["issues"]:
            raise ValueError(meta["issues"])
        scope = "新能源汽车"
        frame = market.filtered_sales(scope, snap)
        active = set(frame.loc[frame.month.eq(snap.cutoff), "vehicle"])
        ambiguous, _ = market.vehicle_identity(frame)
        chosen = sorted(active - ambiguous)
        inputs = [build_context(name, scope, snap) for name in chosen]
        results = []
        for horizon in (1, 3, 6, 12):
            records = []
            for item in inputs:
                study = compare_context(item, horizon, scope, snap)
                if study["available"]:
                    records.append((item["vehicle"], evaluate_factors(study, book)))
            results.append(
                {
                    "horizon": horizon,
                    "eligible": len(records),
                    "common": {key: common_sample(records, key) for key in meta["definitions"]},
                    "factors": {
                        key: summarize(
                            [(name, r) for name, items in records for r in items if r["key"] == key]
                        )
                        for key in meta["definitions"]
                    },
                }
            )
        return {
            "version": version,
            "version_digest": snap.version_digest,
            "cutoff": cutoff,
            "factor_digest": meta["digest"],
            "definitions": meta["definitions"],
            "protocol": meta["protocol"],
            "cohort": chosen,
            "excluded": sorted(active & ambiguous),
            "results": results,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", choices=["baseline", "extended"], default="extended")
    print(
        json.dumps(run(parser.parse_args().version), ensure_ascii=False, allow_nan=False, indent=2)
    )
