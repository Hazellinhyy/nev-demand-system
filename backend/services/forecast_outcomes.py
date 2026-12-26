"""按一次请求绑定的市场版本核对归档预测，不重训、不覆盖任何实验记录。"""

import numpy as np
from fastapi import HTTPException

from ..domain.forecasting import _metrics
from .experiment_service import experiment_detail
from .market_service import (
    BASELINE,
    current_snapshot,
    filtered_sales,
    month_text,
    query_name,
    vehicle_identity,
)


def get_outcomes(run_id: int, user: dict) -> dict:
    run = experiment_detail(run_id, user)
    if run["kind"] != "single" or not run["can_rerun"]:
        raise HTTPException(409, "仅支持有完整输入和摘要的单车预测报告。")
    original = run["result"]["single"]
    scope = original.get("energy_type")
    maker = original.get("maker")
    snap = current_snapshot()
    if not scope or not maker or not original.get("version_digest"):
        raise HTTPException(409, "报告未保留能源范围、厂商或市场版本，无法可靠匹配实绩。")
    if original.get("base_file_digest") != snap.metadata()["base_file_digest"]:
        raise HTTPException(409, "基础销量文件已变化，无法在本版本核对该报告。")
    # 不模糊匹配后续新名称，不按车系名拼接不同编号。只考察本次预测期及其历史。
    cutoff = snap.cutoff.strftime("%Y-%m")
    labels = original["forecast_labels"]
    rows = filtered_sales(scope, snap)
    # 旧报告可能保留基准版查询时的历史名称。只在原始基准版解析，
    # 防止后续新车采用该名称时把新车销量归到旧报告。
    name = original["vehicle"]
    if original.get("version_key") == "baseline":
        name = query_name(name, BASELINE.sales)
    rows = rows.loc[rows.vehicle.eq(name) & rows.maker.eq(maker)]
    periods = rows.month.dt.strftime("%Y-%m")
    rows = rows.loc[periods.isin(original["history_labels"] + labels)]
    ambiguous, _ = vehicle_identity(rows)
    actuals = dict(zip(month_text(rows.month), rows.sales, strict=True))
    last = original["history_labels"][-1]
    conflict = ""
    if ambiguous:
        conflict = "车系编号或月记录不唯一"
    elif actuals.get(last) != original["history_values"][-1]:
        conflict = "训练末月身份或销量未匹配"
    points = []
    for month, pred in zip(labels, original["forecast_values"], strict=True):
        actual = None
        if month > cutoff:
            status = "尚未覆盖"
        elif conflict:
            status = conflict
        elif month not in actuals:
            status = "未匹配同口径实绩"
        else:
            status = "已匹配"
            actual = int(actuals[month])
        points.append(
            dict(
                month=month,
                predicted=pred,
                actual=actual,
                error=pred - actual if actual is not None else None,
                status=status,
            )
        )
    paired = [p for p in points if p["actual"] is not None]
    metrics = None
    if paired:
        metrics = _metrics(
            np.array([p["actual"] for p in paired], dtype=float),
            np.array([p["predicted"] for p in paired], dtype=float),
        )
    return dict(
        run_id=run_id,
        version=snap.label,
        version_digest=snap.version_digest,
        cutoff=cutoff,
        forecast_digest=original["version_digest"],
        energy_type=scope,
        paired=len(paired),
        points=points,
        metrics=metrics,
        note="按报告车系、厂商及能源范围核对。误差为报告中的整数预测减实际销量，"
        "仅对已匹配月份计分，MAPE 跳过实绩为零的月份。"
        "这是相对训练截止月的事后核对，不能证明在实绩公布前已做出预测。",
    )
