"""单车实验模型的车群标定。保存实际使用的乘数与来源摘要，重跑无需访问当前市场。"""

from __future__ import annotations

from functools import lru_cache

import pandas as pd
from fastapi import HTTPException

from ..core.singleflight import singleflight
from ..domain.forecasting import peer
from ..repositories.experiment_repository import snapshot_digest
from .market_service import MarketSnapshot, filtered_sales, vehicle_identity


def calibrate(frame: pd.DataFrame, origin: str) -> dict:
    past = frame.loc[frame.month <= pd.Timestamp(origin + "-01")]
    ambiguous, _ = vehicle_identity(past)
    cohort = peer.cohort_values(past.loc[~past.vehicle.isin(ambiguous)], origin)
    values = cohort.to_numpy(dtype=float)
    return {
        "origin": origin,
        "peers": len(values),
        "factors": peer.factors(values),
        "sample_digest": snapshot_digest(
            {
                "origin": origin,
                "months": pd.DatetimeIndex(cohort.columns).strftime("%Y-%m").tolist(),
                "keys": cohort.index.tolist(),
                "sales": values.astype(int).tolist(),
            }
        ),
    }


@singleflight
@lru_cache(maxsize=8)
def calibration(snapshot: MarketSnapshot, origin: str) -> dict:
    return calibrate(filtered_sales(peer.ENERGY, snapshot), origin)


def inputs(
    snapshot: MarketSnapshot, energy_type: str | None, history: pd.Series, horizon: int
) -> dict:
    if energy_type != peer.ENERGY or horizon != peer.HORIZON:
        raise HTTPException(400, "车群季节修正仅适用新能源汽车范围的 3 个月预测。")
    if len(history) < peer.HISTORY:
        raise HTTPException(400, "车群季节修正至少需要 17 个月连续销量。")
    months = pd.DatetimeIndex(history.index).strftime("%Y-%m").tolist()
    try:
        fit = calibration(snapshot, months[-1])
    except ValueError as exc:
        raise HTTPException(409, "当前车群样本不足或资料不完整，无法计算季节修正。") from exc
    validation = None
    if len(history) >= peer.HISTORY + peer.HORIZON:
        try:
            validation = calibration(snapshot, months[-peer.HORIZON - 1])
        except ValueError:
            # 历史起点的车群不足时不使用今天的车群替代，不报告留出分数。
            pass
    return {"parameters": peer.PARAMETERS, "fit": fit, "validation": validation}


def explanation(context: dict) -> str:
    info = context["fit"]
    scales = "、".join(f"{x:.4f}" for x in info["factors"])
    check = context.get("validation")
    validation = (
        f"留出检验另用截至 {check['origin']} 的 {check['peers']} 个车系标定，"
        + "系数为 "
        + "、".join(f"{x:.4f}" for x in check["factors"])
        + "。"
        if check
        else "留出检验需至少 20 个月连续记录和当时的合格车群，本次样本不足，不评分。"
    )
    return (
        f"车群季节修正为实验模型。以 {info['origin']} 为起点，使用 {info['peers']} 个合格新能源车系。"
        f"本车最近三月按 1、2、3 加权，再依次乘以 {scales}（展示保留四位小数）。" + validation
    )
