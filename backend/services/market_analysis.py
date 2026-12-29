"""市场总览与市场分析共用的统计口径。

总览指标、月度走势、能源结构、车型与厂商排行、导出文件都由同一份筛选结果计算，
页面切换图表、表格或导出时不会出现口径不一致。
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
from functools import lru_cache, partial
from typing import Literal, Optional

import pandas as pd
from fastapi import HTTPException

from ..core.singleflight import singleflight
from ..domain.energy_growth import energy_growth, matched_growth
from ..domain.market_metrics import (
    VEHICLE_KEYS,
    energy_totals,
    month_changes,
    monthly_sales,
    ranked_rows,
    valid_prices,
)
from ..domain.teacher_schema import key as search_key
from ..schemas.analysis import DataProfile
from .market_brand import BRAND_DEFINITION, UNKNOWN_BRAND, brand_name, with_brands
from .market_service import (
    MarketSnapshot,
    current_snapshot,
    filtered_sales,
    get_overview,
    matching_aliases,
    month_text,
    scoped_rows,
    vehicle_code,
)

RANK_SORTS = {"sales", "share", "latest_sales", "mom", "yoy", "name"}
RANK_LABELS = {"vehicle": "车型", "maker": "厂商", "brand": "品牌"}
EXPORT_DIMS = ("monthly", *RANK_LABELS, "energy", "growth")
UNIT = "辆"

DEFINITIONS = {
    "total_sales": "筛选范围内各月车系销量之和",
    "latest_sales": "筛选范围内最后一个有销量记录月份的销量合计",
    "vehicle_count": "筛选范围内出现过的车系名称数量",
    "maker_count": "筛选范围内出现过的厂商数量",
    "mom": "（本月销量 − 上一自然月销量）÷ 上一自然月销量 × 100%，仅在范围内有非零基数时计算",
    "yoy": "（本月销量 − 去年同月销量）÷ 去年同月销量 × 100%，仅在范围内有非零基数时计算",
    "share": "该车型、厂商、品牌或能源类型的销量 ÷ 筛选范围总销量 × 100%，榜单搜索不改变分母",
    "rank": "排名按筛选范围内的累计销量从高到低确定，搜索、翻页和排序不改变名次",
    "rank_month": "末月指筛选范围内最后一个有记录的月份，未观测到的对象不填零，也不沿用旧月数据",
    "months": "筛选范围内有销量记录的月份数",
    "source": "按月汇总车系及所属厂商的销量，销量用于近似观察需求。"
    "原始口径未区分零售与批发，不代表全国市场总量。",
}


def _scope(d: pd.DataFrame, args: dict) -> dict:
    labels = month_text(d.month.drop_duplicates().sort_values())
    ambiguous = bool(args.get("vehicle") and d.ambiguous.any())
    return {
        **args,
        "vehicle": _scope_vehicle(d, args),
        "vehicle_ambiguous": ambiguous,
        "rows": int(len(d)),
        "months": len(labels),
        "start_month": labels[0] if labels else None,
        "end_month": labels[-1] if labels else None,
    }


def _scope_vehicle(d: pd.DataFrame, args: dict) -> str | None:
    vehicle = args.get("vehicle")
    return d.vehicle.iloc[0] if vehicle and not d.empty else vehicle


def _meta(snapshot, energy_type: Optional[str]) -> dict:
    months = month_text(snapshot.sales.month.drop_duplicates().sort_values())
    makers = sorted(filtered_sales(energy_type, snapshot).maker.dropna().unique().tolist())
    return {
        "version": snapshot.label,
        "version_key": snapshot.version_key,
        "version_digest": snapshot.version_digest,
        "cutoff": snapshot.cutoff.strftime("%Y-%m") if not snapshot.sales.empty else None,
        "updated_at": snapshot.updated_at,
        "available_months": months,
        "makers": makers,
        "definitions": DEFINITIONS.copy(),
    }


@dataclass(frozen=True)
class MarketScope:
    start: str | None = None
    end: str | None = None
    energy_type: str | None = None
    maker: str | None = None
    vehicle: str | None = None

    @classmethod
    def from_query(cls, args: dict) -> MarketScope:
        if set(args) - cls.__dataclass_fields__.keys():
            raise HTTPException(400, "包含不支持的筛选条件")
        return cls(**{key: value or None for key, value in args.items()})


@dataclass(frozen=True)
class MarketSummary:
    overview: dict
    ranks: dict[str, list[dict]]


def _rank(frame: pd.DataFrame, dim: str) -> list[dict]:
    if dim == "brand" and not frame.empty:
        frame = with_brands(frame)
    return ranked_rows(frame, dim, UNKNOWN_BRAND)


def _page(
    rows: list[dict],
    dim: str,
    *,
    q: str = "",
    sort: str = "sales",
    order: str = "desc",
    page: int = 1,
    page_size: int = 10,
) -> dict:
    """车型按名称、厂商、能源依据和编号分列；同名车系不合并为一条序列。"""
    if sort not in RANK_SORTS and not (dim in {"maker", "brand"} and sort == "vehicles"):
        raise HTTPException(400, "不支持的排序指标")
    if order not in {"asc", "desc"}:
        raise HTTPException(400, "排序方向应为升序或降序")
    keyword = search_key(q)
    aliases = matching_aliases(keyword) if dim == "vehicle" else set()
    items = [
        item
        for item in rows
        if not keyword
        or keyword in search_key(item["name"])
        or item["name"] in aliases
        or (dim == "vehicle" and keyword in search_key(item["maker"]))
    ]
    descending = order == "desc"
    if sort == "name":
        items.sort(key=lambda item: item["name"].lower(), reverse=descending)
    else:
        # 缺失的环比、同比不参与数值比较，始终按销量排在有数值的记录之后。
        valued = [item for item in items if item[sort] is not None]
        missing = [item for item in items if item[sort] is None]
        # 分母相同，按真实销量比较份额，避免两位小数舍入后同分打乱顺序。
        field = "sales" if sort == "share" else sort
        valued.sort(key=lambda item: item[field], reverse=descending)
        missing.sort(key=lambda item: -item["sales"])
        items = valued + missing
    pages = max(1, -(-len(items) // page_size))
    current = min(page, pages)
    window = items[(current - 1) * page_size : current * page_size]
    return {
        "items": [row.copy() for row in window],
        "total": len(items),
        "page": current,
        "pages": pages,
        "page_size": page_size,
    }


@singleflight
@lru_cache(maxsize=2)
def _profile(snapshot: MarketSnapshot) -> dict:
    return {
        key: value
        for key, value in get_overview(snapshot=snapshot).items()
        if key in DataProfile.model_fields
    }


def _growth(rows: pd.DataFrame, month: str, comparison: Literal["mom", "yoy"]) -> dict:
    result = energy_growth(rows, month, comparison)
    return {**result, "matched": matched_growth(rows, result)}


def _summarize(snapshot: MarketSnapshot, filters: MarketScope) -> MarketSummary:
    args = asdict(filters)
    energy_type = filters.energy_type
    d = scoped_rows(**args, snapshot=snapshot, identify=True)
    scope = _scope(d, args)
    m = monthly_sales(d)
    mom, yoy = month_changes(m)
    latest_sales = int(m.sales.iloc[-1]) if len(m) else 0
    # 指定车型后车系数、厂商数仍按筛选结果统计，不为匹配名称而凑成 1。
    energy = energy_totals(d)
    energy_total = int(energy.sales.sum())
    # 指定止月时严格核对该月，避免误把更早的末次观测当作指定月份的实绩。
    month = filters.end or scope["end_month"]
    ranks = {dim: _rank(d, dim) for dim in ("vehicle", "maker")}
    result = {
        "scope": scope,
        "kpis": {
            "total_sales": int(d.sales.sum()),
            "latest_month": scope["end_month"],
            "latest_sales": latest_sales,
            "vehicle_count": int(d.vehicle.nunique()),
            "maker_count": int(d.maker.nunique()),
            "mom": mom[-1] if mom else None,
            "yoy": yoy[-1] if yoy else None,
        },
        "monthly": [
            {"month": month, "sales": int(sales), "mom": a, "yoy": b}
            for month, sales, a, b in zip(month_text(m.month), m.sales, mom, yoy)
        ],
        "energy": [
            {
                "energy_type": label,
                "sales": int(sales),
                "vehicles": int(vehicles),
                "share": round(100 * sales / energy_total, 2) if energy_total else None,
            }
            for label, sales, vehicles in energy.itertuples(index=False, name=None)
        ],
        "growth": {
            "yoy": _growth(d, month, "yoy"),
            "mom": _growth(d, month, "mom"),
        }
        if month and not d.empty
        else {},
        "top_vehicles": ranks["vehicle"][:10],
        "top_makers": ranks["maker"][:10],
        "meta": _meta(snapshot, energy_type),
        "profile": _profile(snapshot),
    }
    return MarketSummary(result, ranks)


@singleflight
@lru_cache(maxsize=2)
def _reader(snapshot: MarketSnapshot):
    # 缓存跟随快照对象。最多两个版本、每版六组条件，只保留聚合结果，不保存筛选后的整张数据表。
    # 翻页、排序、关键词与导出不改变统计分母，也不生成额外缓存键。
    return singleflight(lru_cache(maxsize=6)(partial(_summarize, snapshot)))


def overview(
    start: Optional[str] = None,
    end: Optional[str] = None,
    energy_type: Optional[str] = None,
    maker: Optional[str] = None,
    vehicle: Optional[str] = None,
) -> dict:
    filters = MarketScope.from_query(
        dict(start=start, end=end, energy_type=energy_type, maker=maker, vehicle=vehicle)
    )
    return deepcopy(_reader(current_snapshot())(filters).overview)


def _checked_snapshot(version_digest: Optional[str]):
    snapshot = current_snapshot()
    if version_digest and version_digest != snapshot.version_digest:
        raise HTTPException(409, "市场数据已更新，请重新加载当前分析后再查询或导出。")
    return snapshot


def ranking(
    dim: str,
    q: str = "",
    sort: str = "sales",
    order: str = "desc",
    page: int = 1,
    page_size: int = 10,
    version_digest: Optional[str] = None,
    **scope_args,
) -> dict:
    if dim not in RANK_LABELS:
        raise HTTPException(400, "排行维度应为车型、品牌或厂商")
    snapshot = _checked_snapshot(version_digest)
    filters = MarketScope.from_query(scope_args)
    scope, meta, _, records = _ranking_source(snapshot, filters, dim)
    return {
        "scope": scope,
        "dim": dim,
        "q": q,
        "sort": sort,
        "order": order,
        **_page(records, dim, q=q, sort=sort, order=order, page=page, page_size=page_size),
        "meta": meta,
    }


def _ranking_source(snapshot: MarketSnapshot, filters: MarketScope, dim: str):
    # 品牌依赖另一份核验目录，保持独立。即使目录损坏，首页和车系、厂商排行仍然可用。
    if dim == "brand":
        args = asdict(filters)
        frame = scoped_rows(**args, snapshot=snapshot, identify=bool(filters.vehicle))
        meta = _meta(snapshot, filters.energy_type)
        meta["definitions"]["brand"] = BRAND_DEFINITION
        records = _rank(frame, dim)
        return _scope(frame, args), meta, int(frame.sales.sum()), records
    result = _reader(snapshot)(filters)
    data = result.overview
    return (
        data["scope"].copy(),
        deepcopy(data["meta"]),
        data["kpis"]["total_sales"],
        result.ranks[dim],
    )


def export_table(
    dim: str,
    *,
    q: str = "",
    sort: str = "sales",
    order: str = "desc",
    comparison: Literal["yoy", "mom"] = "yoy",
    sample: Literal["all", "matched"] = "all",
    version_digest: Optional[str] = None,
    **scope_args,
) -> tuple[str, list[dict]]:
    """导出与页面使用同一筛选和同一排行函数，不接受分页，保证导出结果完整。"""
    if dim not in EXPORT_DIMS:
        raise HTTPException(400, "不支持的导出内容")
    snapshot = _checked_snapshot(version_digest)
    filters = MarketScope.from_query(scope_args)
    if dim in {"monthly", "energy", "growth"}:
        data = _reader(snapshot)(filters).overview
        scope, total = data["scope"], data["kpis"]["total_sales"]
        if dim == "monthly":
            rows = [
                {
                    "月份": row["month"],
                    f"销量（{UNIT}）": row["sales"],
                    "环比（%）": row["mom"],
                    "同比（%）": row["yoy"],
                }
                for row in data["monthly"]
            ]
            title = "月度销量"
        elif dim == "growth":
            full = data["growth"].get(comparison)
            matched = full and full["matched"]
            result = full
            if sample == "matched" and full:
                if not matched or not matched["count"]:
                    raise HTTPException(400, "两期没有可对照的同车系样本")
                result = matched["breakdown"]
            group = "同车系" if sample == "matched" else "全部样本"
            label = "同比" if comparison == "yoy" else "环比"
            title = f"动力销量增长拆解_{label}_{group}"
            rows = [
                {
                    "对比方式": label,
                    "样本口径": group,
                    "可对照车系数": matched["count"] if matched else None,
                    "动力分类改变的可匹配车系数": matched["changed_count"] if matched else None,
                    "本期": result["month"],
                    "基期": result["base_month"],
                    "能源类型": item["energy_type"],
                    "基期销量（辆）": item["base_sales"],
                    "本期销量（辆）": item["sales"],
                    "销量增减（辆）": item["delta"],
                    "分类增速（%）": item["growth_pct"],
                    "基期份额（%）": item["base_share_pct"],
                    "本期份额（%）": item["share_pct"],
                    "份额变化（百分点）": item["share_change_pp"],
                    "增长贡献（百分点）": item["contribution_pp"],
                    "基期样本总销量（辆）": result["base_sales"],
                    "本期样本总销量（辆）": result["sales"],
                    "样本增速（%）": result["growth_pct"],
                    "份额口径": "各期分类销量除以当期样本总销量",
                    "贡献口径": "分类销量增减除以基期样本总销量乘100，缺测或分母为零留空",
                }
                for item in (result["items"] if result else [])
            ]
        else:
            rows = [
                {
                    "能源类型": row["energy_type"],
                    f"销量（{UNIT}）": row["sales"],
                    "车系数量": row["vehicles"],
                    "市场份额（%）": 100 * row["sales"] / total if total else None,
                }
                for row in data["energy"]
            ]
            title = "能源结构"
    else:
        scope, _, total, records = _ranking_source(snapshot, filters, dim)
        label = RANK_LABELS[dim]
        rows = [
            {
                "排名": item["rank"],
                label: item["name"],
                **({"厂商": item["maker"]} if dim == "vehicle" else {"车系数量": item["vehicles"]}),
                **(
                    {
                        "能源类型": item["energy_type"],
                        "车型编号": item["vehicle_id"],
                        "售价（万元）": item["price_range"],
                    }
                    if dim == "vehicle"
                    else {}
                ),
                f"区间销量（{UNIT}）": item["sales"],
                "市场份额（%）": 100 * item["sales"] / total if total else None,
                "有销量月份数": item["months"],
                "末月": item["latest_month"],
                f"末月销量（{UNIT}）": item["latest_sales"],
                "末月环比（%）": item["mom"],
                "末月同比（%）": item["yoy"],
                "最近观测月": item["last_observation"],
                f"最近观测销量（{UNIT}）": item["last_observed_sales"],
            }
            for item in _page(
                records, dim, q=q, sort=sort, order=order, page_size=max(1, len(records))
            )["items"]
        ]
        title = f"{label}销量排行"
    stamp = snapshot.cutoff.strftime("%Y-%m") if not snapshot.sales.empty else "空"
    if rows:
        # CSV 逐行附带口径，保留标准单行表头，方便筛选、拼接和从保存的文件复核分母。
        context = {
            "数据版本": snapshot.label,
            "版本摘要": snapshot.version_digest,
            "版本截止月": stamp,
            "筛选起月": scope_args.get("start") or "不限",
            "筛选止月": scope_args.get("end") or "不限",
            "能源范围": scope_args.get("energy_type") or "全部能源类型",
            "厂商筛选": scope_args.get("maker") or "不限",
            "车型筛选": scope["vehicle"] or "不限",
            f"筛选范围总销量（{UNIT}）": total,
        }
        if dim not in {"monthly", "growth"}:
            context["份额口径"] = (
                "筛选内占比，分母为指定厂商或车型的筛选范围总销量"
                if scope_args.get("maker") or scope_args.get("vehicle")
                else "市场份额，分母为所选时间和能源范围内全部厂商、车型的总销量"
            )
        if dim in RANK_LABELS:
            context.update(
                {"榜单搜索": q.strip(), "排名口径": "按筛选范围累计销量，搜索不改变排名和份额分母"}
            )
        for row in rows:
            row.update(context)
    return f"市场分析_{title}_数据截至{stamp}", rows


def _vehicle_history(snapshot, vehicle, maker, energy_type, variant, vehicle_id) -> pd.DataFrame:
    # 与预测共用全历史身份判定。缩短时间范围不能消除同名歧义。
    if not vehicle.strip():
        raise HTTPException(400, "请提供完整车型名称")
    rows = scoped_rows(
        vehicle=vehicle.strip(), energy_type=energy_type, snapshot=snapshot, identify=True
    )
    if maker:
        rows = rows.loc[rows.maker.eq(maker)]
    if variant:
        rows = rows.loc[rows.energy_type.eq(variant)]
    if vehicle_id is not None:
        # 空字符串明确选择缺号行，省略参数保留唯一车系中早期有号、后来缺号的完整历史。
        rows = rows.loc[rows.vehicle_id.map(vehicle_code).eq(vehicle_code(vehicle_id))]
    if rows.empty:
        raise HTTPException(404, "未找到与车型、厂商、能源和编号匹配的销量记录")
    if rows.maker.nunique() > 1 or rows.code.nunique() > 1 or rows.month.duplicated().any():
        raise HTTPException(409, "该车系有多个身份或同月重复记录，请在车型榜选择厂商和编号后核验。")
    return rows


def vehicle_detail(
    vehicle: str,
    *,
    maker: str | None = None,
    energy_type: str | None = None,
    variant: str | None = None,
    vehicle_id: str | None = None,
    start: str | None = None,
    end: str | None = None,
    version_digest: str | None = None,
) -> dict:
    snapshot = _checked_snapshot(version_digest)
    # 厂商、车型、编号只定位目标。市场分母始终覆盖同一能源及时间范围内的所有厂商。
    market = scoped_rows(start, end, energy_type, snapshot=snapshot, identify=True)
    history = _vehicle_history(snapshot, vehicle, maker, energy_type, variant, vehicle_id)
    first = history.iloc[0]
    target = market.vehicle.eq(first.vehicle) & market.maker.eq(first.maker)
    if vehicle_id is not None:
        # 非歧义的车系在常规榜单中合并缺号月份。显式指定编号时按真实编号分列。
        market.loc[target, "code"] = market.loc[target, "vehicle_id"].map(vehicle_code)
        target &= market.code.eq(vehicle_code(vehicle_id))
    else:
        target &= market.code.eq(first.code)
    if variant:
        target &= market.energy_type.eq(variant)
    selected = market.loc[target].sort_values("month")
    if selected.empty:
        raise HTTPException(404, "所选时间范围没有该车型的销量记录，请调整时间范围。")

    # 从榜单进入时保留能源分列口径。未指定能源行时，合计同一身份各期的能源类型。
    keys = VEHICLE_KEYS if variant else ["vehicle", "maker", "code"]
    identity = tuple(selected.iloc[0][keys])
    monthly = market.groupby(["month", *keys]).sales.sum()
    market_totals = monthly.groupby("month").sum()
    totals = monthly.groupby(keys).sum()
    # 与默认销量榜相同，同销量按分组键的固定顺序排列。
    ranks = (
        monthly.groupby("month")
        .rank(method="first", ascending=False)
        .xs(identity, level=tuple(keys))
        .to_dict()
    )
    rank = int(totals.rank(method="first", ascending=False).to_dict()[identity])
    market_sales = int(totals.sum())
    total = int(selected.sales.sum())
    mom, yoy = month_changes(selected)
    prices = valid_prices(selected)
    valid = selected[prices.notna()]
    latest = selected.iloc[-1]
    brand = brand_name(first.vehicle, first.maker)
    return {
        "vehicle": first.vehicle,
        "maker": first.maker,
        "brand": brand,
        "brand_source": "汽车之家车系目录 · 车系与厂商唯一匹配"
        if brand != UNKNOWN_BRAND
        else "汽车之家车系目录缺少唯一匹配",
        "energy_type": " / ".join(selected.energy_type.unique()),
        "vehicle_id": latest.code or None,
        "ambiguous": bool(first.ambiguous),
        "price_range": prices.dropna().iloc[-1] if len(valid) else None,
        "price_month": valid.month.iloc[-1].strftime("%Y-%m") if len(valid) else None,
        "scope": _scope(
            selected,
            {
                "start": start,
                "end": end,
                "energy_type": energy_type,
                "maker": first.maker,
                "vehicle": first.vehicle,
            },
        ),
        "meta": _meta(snapshot, energy_type),
        "market_start": market_totals.index.min().strftime("%Y-%m"),
        "market_end": market_totals.index.max().strftime("%Y-%m"),
        "kpis": {
            "total_sales": total,
            "latest_month": latest.month.strftime("%Y-%m"),
            "latest_sales": int(latest.sales),
            "mom": mom[-1],
            "yoy": yoy[-1],
            "market_sales": market_sales,
            "market_vehicles": len(totals),
            "share": round(100 * total / market_sales, 2) if market_sales else None,
            "rank": rank,
        },
        "monthly": [
            {
                "month": month.strftime("%Y-%m"),
                "sales": int(sales),
                "energy_type": label,
                "price_range": None if pd.isna(price) else price,
                "mom": a,
                "yoy": b,
                "share": round(100 * sales / int(base), 2) if base else None,
                "market_sales": int(base),
                "rank": int(ranks[month]),
            }
            for month, sales, label, price, a, b, base in zip(
                selected.month,
                selected.sales,
                selected.energy_type,
                prices,
                mom,
                yoy,
                market_totals.loc[selected.month],
                strict=True,
            )
        ],
    }
