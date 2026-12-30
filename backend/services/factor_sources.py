"""将各来源冻结为一个试验输入包。历史试验只读本地数据，网页查询不会临时抓取。"""

from __future__ import annotations

import json
import logging
import math
from datetime import date
from hashlib import sha256
from urllib.parse import urlsplit

from ..core.config import ROOT
from ..domain.energy_types import NEV_TYPES
from ..domain.forecasting.factor_study import (
    PROTOCOL,
    FactorBook,
    Signal,
    advance,
    evaluate_factors,
)
from ..schemas.forecast import FactorCohort

_DIRECTORY = ROOT / "data" / "industry"
_DEFINITIONS = {
    "policy": "起点月末已公告的目标月购置税减免比例、次月优惠收紧标记及报废换购补贴上限。只反映符合条件的政策档位。",
    "charging": "国家能源局全国公共充电枪月末存量环比（%），按两份月报中较晚的发布日期使用。",
    "price": "国家统计局汽车制造业出厂价格环比（%），含非新能源产品。反映行业价格环境，不能代表本车成交价。",
    "attention": "中国汽车流通协会汽车消费指数，综合购车意向、搜索关注与交易环节。覆盖汽车市场，不能代表单一车系的搜索量或订单。",
    "combined": "所有预测步都能同时取得四项可用特征时，才加入四组变量一同拟合。",
}


def _safe_date(value: str) -> str:
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("外部数据日期无效")
    return value


def _rows(name: str) -> list[dict]:
    items = json.loads((_DIRECTORY / name).read_text(encoding="utf-8"))
    if not isinstance(items, list) or not items:
        raise ValueError("外部数据源为空")
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("url"), str):
            raise ValueError("缺少来源")
        link = urlsplit(item["url"])
        if link.scheme != "https" or not link.hostname or link.username or link.password:
            raise ValueError("外部数据缺少有效来源地址")
    return items


def _series(items: list[dict], cutoff: str) -> list[Signal]:
    seen = set()
    result: list[Signal] = []
    for row in items:
        month = _safe_date(row["month"] + "-01")[:7]
        available = _safe_date(row.get("published") or row.get("available") or "")
        value = row["value"]
        if month in seen or available[:7] <= month:
            raise ValueError("外部月份重复或可用日早于完整统计期")
        if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1e12:
            raise ValueError("数值不合法")
        seen.add(month)
        if available[:7] <= cutoff:
            result.append(
                Signal(month=month, value=float(value), available=available, url=row["url"])
            )
    return sorted(result, key=lambda r: r["month"])


def _charging(items: list[dict], cutoff: str) -> list[Signal]:
    # 对连续自然月存量取增速，避免用长时间单调上升的累计规模替代趋势。
    values = {r["month"]: r for r in items}
    changes = []
    for row in items:
        previous = values.get(advance(row["month"], -1))
        if previous:
            changes.append(
                {
                    "month": row["month"],
                    "url": row["url"],
                    "published": max(previous["published"], row["published"]),
                    "value": round(100 * (row["public"] / previous["public"] - 1), 6),
                }
            )
    return _series(changes, cutoff)


def _policies(cutoff: str) -> list[dict]:
    events = _rows("policy.json")
    seen: list[dict] = []
    for event in events:
        key = (event["kind"], _safe_date(event["published"]), _safe_date(event["start"]))
        if key[0] not in ("tax", "scrap") or key[2] > _safe_date(event["end"]):
            raise ValueError("政策事件冲突")
        if any(
            row["kind"] == key[0]
            and row["published"] == key[1]
            and row["start"] <= event["end"]
            and row["end"] >= key[2]
            for row in seen
        ):
            raise ValueError("同日公布的同类政策适用期重叠")
        rate, cap = event["rate"], event["cap_yuan"]
        if (key[0] == "tax" or rate is not None) and (
            type(rate) not in (int, float) or not 0 <= rate <= 1
        ):
            raise ValueError("政策比例无效")
        if (key[0] == "scrap" or cap is not None) and (
            type(cap) not in (int, float) or not 0 < cap <= 1e6
        ):
            raise ValueError("政策上限无效")
        seen.append(event)
    return [row for row in events if row["published"][:7] <= cutoff]


def factor_book(cutoff: str, charging: list[dict]) -> tuple[FactorBook, dict]:
    issues: dict[str, str] = {}

    def load(key, reader):
        try:
            rows = reader()
            if not rows:
                issues[key] = "截至本次销量快照，尚无可用记录。"
            return rows
        except (OSError, KeyError, TypeError, ValueError, OverflowError):
            logging.exception("外部因素 %s 未通过核对", key)
            issues[key] = "来源缺失或数据校验失败，该组暂停使用。"
            return []

    events = load("policy", lambda: _policies(cutoff))
    series = {
        "charging": load("charging", lambda: _charging(charging, cutoff)),
        "price": load("price", lambda: _series(_rows("auto_ppi.json"), cutoff)),
        "attention": load("attention", lambda: _series(_rows("consumption_index.json"), cutoff)),
    }
    payload = {"events": events, "series": series, "definitions": _DEFINITIONS}
    digest = sha256(
        json.dumps(
            payload, sort_keys=True, allow_nan=False, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()
    return FactorBook(events, series), {
        **payload,
        "issues": issues,
        "protocol": PROTOCOL,
        "digest": digest,
    }


def _cohort(study: dict, metadata: dict) -> dict | None:
    """仅复用与本次销量、外部信息和方法相符的批量回测，不在网页请求中拟合数百个车系。"""
    version = study["version_key"]
    if version not in ("baseline", "extended") or study["energy_type"] != "新能源汽车":
        return None
    try:
        path = _DIRECTORY / "backtests" / f"{version}.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        if (
            report["version"] != version
            or report["cutoff"] != study["as_of"]
            or report["version_digest"] != study["version_digest"]
            or report["factor_digest"] != metadata["digest"]
            or report["protocol"] != PROTOCOL
        ):
            return None
        groups = next(r["common"] for r in report["results"] if r["horizon"] == study["horizon"])
        joint = groups["combined"]
        if not joint["vehicles"]:
            return None
        rows = []
        for key in _DEFINITIONS:
            record = groups[key]
            if (
                any(record[k] != joint[k] for k in ("vehicles", "points", "actual"))
                or record["scores"]["baseline"] != joint["scores"]["baseline"]
                or record["scores"]["average"] != joint["scores"]["average"]
                or record["wins"] > joint["vehicles"]
            ):
                return None
            rows.append(
                dict(key=key, wape=record["scores"]["prediction"]["wape"], wins=record["wins"])
            )
        return FactorCohort(
            vehicles=joint["vehicles"],
            points=joint["points"],
            origins=sorted(joint["by_origin"]),
            baseline=joint["scores"]["baseline"]["wape"],
            average=joint["scores"]["average"]["wape"],
            rows=rows,
        ).model_dump()
    except (OSError, KeyError, TypeError, ValueError, StopIteration, OverflowError):
        logging.warning("无可核验的全车系回测，保留单车试验", exc_info=True)
        return None


def attach_factors(study: dict, book: FactorBook, metadata: dict) -> dict:
    origins = [w["train_end"] for w in study["windows"]] + [study["as_of"]]
    reason = ""
    if study["energy_type"] not in NEV_TYPES | {"新能源汽车"}:
        reason = "外部因素检验限定新能源车系。请选择新能源汽车或具体新能源动力类型。"
    if not study["available"]:
        reason = study["reason"]
    return {
        **metadata,
        "reason": reason,
        "at_origin": {m: book.measures(m) for m in origins},
        "results": [] if reason else evaluate_factors(study, book),
        "cohort": None if reason or metadata["issues"] else _cohort(study, metadata),
    }
