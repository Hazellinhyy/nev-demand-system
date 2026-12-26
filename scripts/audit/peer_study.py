"""车群季节修正实验。已观察数据独立回放，十月起点只封存预测，原有档案始终只读。"""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from backend.domain.forecasting import peer
from backend.repositories.experiment_repository import snapshot_digest
from backend.services import market_service as market
from backend.services import recommendation_study as archives
from backend.services.peer_forecast import calibrate
from scripts.audit import forward_study as forward
from scripts.audit import rolling_study as rolling
from scripts.paths import RECHECKS
from scripts.snapshot import isolated_snapshot

REPLAY_SHA256 = "7a24e50a3fa184fefd7228a57a055b05a20c1482d9dc215a66dde1311ba21ec7"
METHODS = ("peer", "weighted", "stable", "average", "seasonal", "legacy")


def predict_at(frame, origin, reference):
    """先固定整个入组名单的预测。校验输入时不使用外层成绩、存续情况或方法成败。"""
    rows, _ = rolling.sample(frame, origin)
    fit = calibrate(frame, origin)
    frozen = []
    for r, ref in zip(rows, reference, strict=True):
        if snapshot_digest(r) != ref["input_digest"] or any(
            ref[k] != r[k] for k in ("origin", "vehicle", "maker")
        ):
            raise ValueError("车系身份、起点或训练摘要与原实验有差异")
        prediction = peer.predict(np.asarray(r["values"], dtype=float), fit).tolist()
        frozen.append(
            {k: ref[k] for k in ("vehicle", "maker", "origin", "input_digest")}
            | {"peer": prediction}
        )
    return fit, frozen


def stats(rows):
    if not rows:
        raise ValueError("缺少完整配对，不能报告结果")

    def error(r, key):
        return sum(abs(x - y) for x, y in zip(r["predictions"][key], r["actual"], strict=True))

    diffs = [error(r, "peer") - error(r, "weighted") for r in rows]
    return {
        "paired": len(rows),
        "points": len(rows) * peer.HORIZON,
        "wins": sum(d < -1e-8 for d in diffs),
        "ties": sum(abs(d) <= 1e-8 for d in diffs),
        "losses": sum(d > 1e-8 for d in diffs),
        "scores": rolling.metrics(rows, METHODS),
    }


def replay(frame, archive, origins):
    windows, records = [], []
    for origin in origins:
        reference = [r for r in archive["records"] if r["origin"] == origin]
        calibration, forecasts = predict_at(frame, origin, reference)
        group = [
            {**r, "predictions": {**r["predictions"], "peer": f["peer"]}}
            for r, f in zip(reference, forecasts, strict=True)
            if r["status"] == "paired"
        ]
        records.extend(group)
        windows.append(
            {
                "origin": origin,
                "months": rolling.targets(origin),
                "calibration": calibration,
                "eligible": len(reference),
                **stats(group),
            }
        )
    summary = stats(records)
    original = archive["summary"]
    if len(records) != original["paired"] or any(
        original["scores"][k] != summary["scores"][k] for k in rolling.METHODS
    ):
        raise ValueError("配对分母或原五种方法的指标发生变化")
    return {
        "windows": windows,
        "summary": summary,
        "records": [
            {
                k: r[k]
                for k in ("origin", "vehicle", "maker", "actual", "predictions", "input_digest")
            }
            for r in records
        ],
    }


def build():
    version, frame = rolling.base()
    replay_bytes = (forward.ARCHIVE.parent / "原样本五种方法回放.json").read_bytes()
    if hashlib.sha256(replay_bytes).hexdigest() != REPLAY_SHA256:
        raise ValueError("原样本回放摘要不符")
    historical = replay(frame, json.loads(archives.read_rolling_study()), rolling.ORIGINS)
    extra = replay(frame, json.loads(replay_bytes), ["2026-05"])
    future = forward.archive()
    with isolated_snapshot("extended"):
        snap = market.current_snapshot()
        if snap.metadata() != future["version"]:
            raise ValueError("扩展快照与封存实验不一致")
        calibration, pending = predict_at(
            market.filtered_sales(peer.ENERGY, snap), forward.ORIGIN, future["records"]
        )
    return {
        "algorithm": peer.NAME,
        "parameters": peer.PARAMETERS,
        "sources": {
            "baseline": version["version_digest"],
            "rolling": archives.ROLLING_SHA256,
            "replay": REPLAY_SHA256,
            "forward": forward.SHA256,
        },
        "historical": historical,
        "additional": extra,
        "pending": {
            "version": future["version"]["version_digest"],
            "calibration": calibration,
            "months": future["months"],
            "records": pending,
        },
    }


def verify():
    report = json.loads(archives.read_peer_study())
    if report != build():
        raise ValueError("重新计算的车群标定、预测或指标与归档不一致")
    return report


def score_packages(paths):
    """从原档案取预测，不接触运行库。只对全部方法均有效的同一批实绩评分。"""
    report = json.loads(archives.read_peer_study())
    frozen = report["pending"]
    checked = forward.score_packages(paths)
    if (
        checked["archive_sha256"] != report["sources"]["forward"]
        or checked["origin"] != frozen["calibration"]["origin"]
        or checked["months"] != frozen["months"]
        or forward.archive()["version"]["version_digest"] != frozen["version"]
    ):
        raise ValueError("原实验版本或目标月与车群档案不一致")
    result = {
        **checked,
        "peer_archive_sha256": archives.PEER_SHA256,
        "calibration": frozen["calibration"],
    }
    if checked["pending"]:
        return result
    return {**result, **merge_scores(checked["records"], frozen["records"])}


def merge_scores(scored, predictions):
    """按原顺序逐一核对身份，保留所有缺失和失败，按共同成功样本计分。"""
    records = []
    for r, f in zip(scored, predictions, strict=True):
        if any(r[k] != f[k] for k in ("vehicle", "maker", "origin", "input_digest")):
            raise ValueError("实绩对应的车系或训练输入与车群档案不一致")
        records.append({**r, "predictions": {**r["predictions"], "peer": f["peer"]}})
    paired = [r for r in records if r["status"] == "paired"]
    return {
        "eligible": len(records),
        "missing": sum(r["status"] == "missing" for r in records),
        "failed": sum(r["status"] == "failed" for r in records),
        "records": records,
        "summary": stats(paired) if paired else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify", action="store_true")
    mode.add_argument(
        "--score",
        nargs="*",
        type=Path,
        metavar="PACKAGE",
        help="校验后到整月包，三个月齐全后按封存预测计分",
    )
    parser.add_argument("--output", type=Path, help="仅写新文件，不覆盖归档或已有评分")
    args = parser.parse_args()
    if args.verify:
        if args.output:
            parser.error("验档不写入文件")
        report = verify()
    elif args.score is not None:
        result = score_packages(args.score)
        if result["pending"]:
            print("未齐，不计分。等待月份", *result["pending"])
        else:
            path = args.output or RECHECKS / "peer_scores.json"
            forward.write_new(path, result)
            print(path, result["summary"] or "无完整配对，不计分")
        return
    else:
        report = build()
        path = args.output or RECHECKS / "peer_study.json"
        forward.write_new(path, report)
        print(path, hashlib.sha256(path.read_bytes()).hexdigest())
    for k in ("historical", "additional"):
        print(k, report[k]["summary"])
    print("待实绩核对", len(report["pending"]["records"]), "个车系")


if __name__ == "__main__":
    main()
