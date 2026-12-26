"""只读复用研究档案、滞后特征和滚动回测。情景以所选车系为边界。"""

from __future__ import annotations

from math import fsum
from statistics import median

from fastapi import HTTPException

from ..domain.research import STAGES, rolling_analysis
from ..schemas.research_comparison import ComparisonOptions
from .market_service import current_snapshot
from .research_assets import (
    books_for,
    event_signals,
    get_release,
    reconcile,
    validate_entries,
    vehicle_ranges,
)

_SCENARIOS = (
    ("conservative", "保守", -1, "kwh_min"),
    ("base", "基准", 0, "kwh_median"),
    ("optimistic", "乐观", 1, "kwh_max"),
)


def _select(user: dict, params: ComparisonOptions) -> list[dict]:
    available = {b["key"]: b for b in books_for(user, include_id=True) if b["kind"] == "rolling"}
    if any(k not in available for k in params.books):
        raise HTTPException(404, "销量档案不可用，请核对档案类型和审核状态。")
    books = [available[k] for k in params.books]
    if len({b["vehicle"] for b in books}) != len(books):
        raise HTTPException(422, "每个车系只能选择一份销量档案。")
    if len({(b["rows"][0]["month"], b["cutoff"]) for b in books}) != 1:
        raise HTTPException(422, "请选择起始月和训练截止月相同的档案。")
    # 归档时已核对实绩、预测区间连续。拒绝凭空补足较短档案中的未来月份。
    if any(len(b["rows"]) - b["count"] < params.horizon for b in books):
        raise HTTPException(422, "所选档案的共同预测月份不足，请缩短预测周期。")
    return books


def _capacity(basis: dict) -> dict:
    configs = basis.get("configs", [])
    # 去重后再取中位数，避免某个容量恰好有更多款型就被当成更高销量权重。
    caps = sorted({c["kwh"] for c in configs})
    return {
        "month": basis.get("month"),
        "digest": basis.get("digest"),
        "configs": configs,
        "kwh_min": caps[0] if caps else None,
        "kwh_median": median(caps) if caps else None,
        "kwh_max": caps[-1] if caps else None,
    }


def _ablation(result: dict, horizon: int) -> dict:
    """只统计所选完整路径，不把别的窗口中相同起点及步长再计入。"""
    rows = [r for r in result["details"] if r["horizon"] == horizon]
    scores = {s["name"]: s["mae"] for s in result["scores"] if s["horizon"] == horizon}
    regression, adjusted = STAGES[-2:]
    differences = [abs(r[regression] - r["actual"]) - abs(r[adjusted] - r["actual"]) for r in rows]
    tolerance = 1e-6
    return dict(
        origins=len({r["origin"] for r in rows}),
        months=len({r["month"] for r in rows}),
        count=len(rows),
        changed=sum(abs(r[regression] - r[adjusted]) > tolerance for r in rows),
        improved=sum(d > tolerance for d in differences),
        worsened=sum(d < -tolerance for d in differences),
        naive_mae=scores[STAGES[0]],
        regression_mae=scores[regression],
        adjusted_mae=scores[adjusted],
    )


def _vehicle(book: dict, params: ComparisonOptions, checks: list[dict], basis: dict) -> dict:
    try:
        result = rolling_analysis(
            dict(book=book, gate=params.gate, events=event_signals(book), checks=checks)
        )
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, "两阶段研究计算失败，请检查销量序列及特征参数。") from exc
    n = book["count"]
    return {
        "vehicle": book["vehicle"],
        "maker": book["maker"],
        "book": book["sha256"],
        "archive_id": book.get("archive_id"),
        "history": result["series"][:n],
        "forecast": result["series"][n : n + params.horizon],
        "ablation": _ablation(result, params.horizon),
        "scores": [
            s
            for s in result["scores"]
            if s["horizon"] == params.horizon and s["name"] in STAGES[-2:]
        ],
        "capacity": _capacity(basis),
    }


def _totals(rows: list[dict]) -> dict:
    # 没有容量依据时不能将未覆盖车系当成零电量，也不能把部分合计作为完整结果。
    complete = all(r["gwh"] is not None for r in rows)
    return {
        "sales": fsum(r["sales"] for r in rows),
        "gwh": fsum(r["gwh"] for r in rows) if complete else None,
    }


def _scenario(
    vehicles: list[dict], months: list[str], key: str, name: str, change: float, field: str
) -> dict:
    points, monthly = [], []
    for i, month in enumerate(months):
        rows = []
        for v in vehicles:
            forecast = v["forecast"][i]["stage_two"]
            sales = forecast * (1 + change / 100)
            kwh = v["capacity"][field]
            rows.append(
                dict(
                    vehicle=v["vehicle"],
                    month=month,
                    forecast_sales=forecast,
                    sales=sales,
                    kwh=kwh,
                    gwh=sales * kwh / 1_000_000 if kwh is not None else None,
                )
            )
        points.extend(rows)
        monthly.append(dict(month=month, **_totals(rows)))
    return dict(
        key=key, name=name, change_pct=change, points=points, monthly=monthly, **_totals(monthly)
    )


def compare_research(user: dict, params: ComparisonOptions) -> dict:
    books = _select(user, params)
    digest, release = get_release(params.release_id)
    validate_entries(release)
    snapshot = current_snapshot()
    cutoff = books[0]["cutoff"]
    # 配置限于各车在当前市场版本中、研究截止月及以前的最近观测月。
    ranges = {r["vehicle"]: r for r in vehicle_ranges(cutoff, snapshot)}
    vehicles = [
        _vehicle(b, params, reconcile(b, release["items"], snapshot), ranges.get(b["vehicle"], {}))
        for b in books
    ]
    months = [r["month"] for r in vehicles[0]["forecast"]]
    return dict(
        **snapshot.metadata(),
        release_id=params.release_id,
        supplement_hash=digest,
        as_of=cutoff,
        horizon=params.horizon,
        gate=params.gate,
        change_pct=params.change_pct,
        months=months,
        vehicles=vehicles,
        scenarios=[
            _scenario(vehicles, months, key, name, sign * params.change_pct, field)
            for key, name, sign, field in _SCENARIOS
        ],
        protocol=(
            "同一时期的销量档案从 18 个月起逐月扩窗。销量回归与特征修正使用相同训练期，"
            "仅使用预测起点已记录的特征。对照列保留原档预测。市场版本与补充资料用于核对后到实绩，"
            "不参与训练。这是按观测月回顾的研究，不能证明当时已取得全部历史资料。"
        ),
        assumptions=(
            "保守、基准、乐观情景分别下调、维持、上调特征修正后的销量。"
            "采用容量依据月及以前已上市的配置，分别取不同容量的最小值、中位数和最大值。"
            "缺少分配置销量权重与停售记录。缺少任一车系容量时不合计电量。"
            "情景仅描述所选车系，不能代表全国装车量或统计预测区间。"
        ),
    )
