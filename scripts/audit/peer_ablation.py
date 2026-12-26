"""只读复核季节比来源和修正权重。运行 python -m scripts.audit.peer_ablation 输出 JSON。"""

import json

import numpy as np

from backend.repositories.experiment_repository import snapshot_digest
from backend.services.recommendation_study import PEER_SHA256, read_peer_study
from scripts.audit import rolling_study as rolling


def replay(frame, section):
    """按训练期全部入组车系标定，计算完成后才按原档的共同配对名单计分。"""
    predictions = {}
    for window in section["windows"]:
        origin = window["origin"]
        rows, _ = rolling.sample(frame, origin)
        if len(rows) != window["eligible"]:
            raise ValueError(f"{origin} 训练名单发生变化")
        history = np.asarray([r["values"][-15:] for r in rows], dtype=float)
        base = history[:, :3].mean(axis=1)
        valid = base > 0
        ratios = np.ones((len(rows), 3))
        ratios[valid] = np.clip(history[valid, 3:6] / base[valid, None], 0, 2)
        median = np.median(ratios[valid], axis=0)
        for i, row in enumerate(rows):
            others = valid.copy()
            others[i] = False
            if others.sum() < 10:
                raise ValueError(f"{origin} 排除本车后车群不足 10 个")
            level = np.average(history[i, -3:], weights=[1, 2, 3])
            preds = {
                f"{source}_{weight}": level * (1 + weight / 100 * (ratio - 1))
                for source, ratio in (("own", ratios[i]), ("peer", median))
                for weight in (33, 50)
            }
            preds["peer_50_ex_self"] = level * (1 + 0.5 * (np.median(ratios[others], axis=0) - 1))
            predictions[snapshot_digest(row)] = preds

    result = []
    for record in section["records"]:
        preds = predictions[record["input_digest"]]
        for method, original in (("own_33", "weighted"), ("peer_50", "peer")):
            if not np.allclose(preds[method], record["predictions"][original], rtol=0, atol=1e-8):
                raise ValueError(f"{record['origin']} {record['vehicle']} 与原档预测不符")
        result.append(dict(origin=record["origin"], actual=record["actual"], predictions=preds))
    return result


def summarize(rows):
    return {
        "paired": len(rows),
        "points": 3 * len(rows),
        "scores": rolling.metrics(rows, rows[0]["predictions"]),
    }


def build():
    archive = json.loads(read_peer_study())
    version, frame = rolling.base()
    if archive["sources"]["baseline"] != version["version_digest"]:
        raise ValueError("训练数据版本与原档不符")
    history = replay(frame, archive["historical"])
    return {
        "archive_sha256": PEER_SHA256,
        "note": "已知实绩的探索性回放。own 为本车，peer 为车群，33/50 表示修正百分比，ex_self 为剔除本车。按未取整预测计分。",
        "historical": summarize(history),
        "excluding_november_origins": summarize(
            [r for r in history if not r["origin"].endswith("-11")]
        ),
        "additional": summarize(replay(frame, archive["additional"])),
    }


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=2, allow_nan=False))
