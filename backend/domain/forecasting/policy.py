"""全国新能源乘用车政策。每条训练样本均以自己的预测起点为信息截止月。"""

from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta


def _month_end(month: str) -> date:
    try:
        first = date.fromisoformat(f"{month}-01")
    except ValueError:
        raise ValueError("月份应为 YYYY-MM") from None
    if first.isoformat()[:7] != month:
        raise ValueError("月份应为 YYYY-MM")
    return first.replace(day=monthrange(first.year, first.month)[1])


def _rule(events: list[dict], kind: str, day: date) -> dict | None:
    """只接收已公告的记录。适用期重叠时按公告日选择修订版，与文件行序无关。"""
    matched = [
        event
        for event in events
        if event["kind"] == kind
        and date.fromisoformat(event["start"]) <= day <= date.fromisoformat(event["end"])
    ]
    if not matched:
        return None
    latest = max(event["published"] for event in matched)
    rules = [event for event in matched if event["published"] == latest]
    if len(rules) != 1:
        raise ValueError("同一日期出现多条适用的同类政策，需核对原文")
    return rules[0]


def policy_features(events: list[dict], origin: str, target: str) -> dict[str, float | None]:
    """按起点月末已公开的公告取目标月末档位。未公告或不适用的数值保留缺失。"""
    cutoff, day = _month_end(origin), _month_end(target)
    if day < cutoff:
        raise ValueError("目标月不得早于预测起点，避免用追溯调整改写早期特征")
    known = [event for event in events if date.fromisoformat(event["published"]) <= cutoff]
    tax = _rule(known, "tax", day)
    scrap = _rule(known, "scrap", day)
    # 下一月的政策也须在同一起点已公开。单纯到期不代表下月优惠已取消。
    upcoming = _rule(known, "tax", day + timedelta(days=1)) if day < date.max else None
    cut = None
    if tax and upcoming:
        cap, new_cap = tax["cap_yuan"], upcoming["cap_yuan"]
        tighter = new_cap is not None and (cap is None or new_cap < cap)
        cut = float(upcoming["rate"] < tax["rate"] or tighter)
    return {
        "tax_relief_rate": tax["rate"] if tax else None,
        "tax_cap_yuan": tax["cap_yuan"] if tax else None,
        "tax_cut_next_month": cut,
        "scrap_cap_yuan": scrap["cap_yuan"] if scrap else None,
        "scrap_price_rate": scrap["rate"] if scrap else None,
    }
