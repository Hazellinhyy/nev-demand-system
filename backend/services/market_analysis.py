"""市场总览与市场分析共用的统计口径。

总览指标、月度走势、能源结构、车型与厂商排行、导出文件都由同一份筛选结果计算，
页面切换图表、表格或导出时不会出现口径不一致。
"""

from __future__ import annotations

from typing import Optional

import pandas as pd
from fastapi import HTTPException

from ..domain.teacher_schema import EMPTY
from ..domain.teacher_schema import key as search_key
from ..schemas.analysis import DataProfile
from .market_brand import BRAND_DEFINITION, UNKNOWN_BRAND, brand_name, with_brands
from .market_service import (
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
VEHICLE_KEYS = ["vehicle", "maker", "energy_type", "code"]
EXPORT_DIMS = ("monthly", *RANK_LABELS, "energy")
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


def _ratio(current: Optional[float], previous: Optional[float]) -> Optional[float]:
    if current is None or previous is None or previous == 0:
        return None
    return round(100 * (current - previous) / abs(previous), 2)


def _monthly(d: pd.DataFrame) -> pd.DataFrame:
    return d.groupby("month", as_index=False).sales.sum().sort_values("month")


def _changes(m: pd.DataFrame) -> tuple[list[Optional[float]], list[Optional[float]]]:
    """只在上一自然月、去年同月确实存在时计算，缺月不按零处理。"""
    stamps, values = m.month.tolist(), m.sales.astype(float).tolist()
    index = {stamp: i for i, stamp in enumerate(stamps)}
    mom, yoy = [], []
    for stamp, value in zip(stamps, values):
        previous = index.get(stamp - pd.DateOffset(months=1))
        same = index.get(stamp - pd.DateOffset(months=12))
        mom.append(_ratio(value, values[previous]) if previous is not None else None)
        yoy.append(_ratio(value, values[same]) if same is not None else None)
    return mom, yoy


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
        "definitions": DEFINITIONS,
    }


def _prices(frame: pd.DataFrame) -> pd.Series:
    """只认销量行的报价，不拿目录现价回填历史缺口。"""
    text = frame.price_range.astype("string").fillna("").str.strip()
    return text.mask(text.isin(EMPTY) | text.str.fullmatch(r"0+(?:\.0+)?(?:\s*-\s*0+(?:\.0+)?)?"))


def _rank(
    d: pd.DataFrame,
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
    if d.empty:
        return {"items": [], "total": 0, "page": 1, "pages": 1, "page_size": page_size}
    frame = with_brands(d) if dim == "brand" else d
    keys = VEHICLE_KEYS if dim == "vehicle" else [dim]
    if dim == "vehicle":
        ambiguous = set(d.loc[d.ambiguous, "vehicle"])
    monthly = (
        frame.groupby(keys + ["month"], as_index=False).sales.sum().sort_values(keys + ["month"])
    )
    grouped = monthly.groupby(keys, as_index=False).agg(
        sales=("sales", "sum"),
        months=("month", "nunique"),
        last_observation=("month", "max"),
        last_observed_sales=("sales", "last"),
    )
    if dim != "vehicle":
        grouped["vehicles"] = grouped[dim].map(frame.groupby(dim).vehicle.nunique())
    else:
        priced = frame.assign(price=_prices(frame)).dropna(subset=["price"]).sort_values("month")
        price_of = priced.groupby(keys).price.last().to_dict()
    lookup = {
        (*key, int(month)): int(sales)
        for key, month, sales in zip(
            monthly[keys].itertuples(index=False, name=None),
            monthly.month.dt.year * 12 + monthly.month.dt.month,
            monthly.sales,
        )
    }
    total = int(d.sales.sum())
    # groupby 默认按键排列，稳定排序使同销量时的先后顺序与详情页一致。
    # 先确定全榜名次，再按关键词筛选。未识别品牌是未归属销量的集合，不是品牌。
    grouped = grouped.sort_values("sales", ascending=False, kind="stable")
    reference = monthly.month.max()
    last = reference.year * 12 + reference.month
    reference_label = reference.strftime("%Y-%m")
    keyword = search_key(q)
    aliases = matching_aliases(keyword) if dim == "vehicle" else set()
    items = []
    rank = 0
    for row in grouped.itertuples(index=False):
        row_name = getattr(row, dim)
        unassigned = dim == "brand" and row_name == UNKNOWN_BRAND
        if not unassigned:
            rank += 1
        identity = [getattr(row, key) for key in keys]
        if (
            keyword
            and keyword not in search_key(row_name)
            and row_name not in aliases
            and (dim != "vehicle" or keyword not in search_key(row.maker))
        ):
            continue
        # 所有对象在同一末月比较。停销车型保留最后的真实观测，不能混入当期榜单。
        latest = lookup.get((*identity, last))
        previous = lookup.get((*identity, last - 1))
        same = lookup.get((*identity, last - 12))
        item = {
            "rank": None if unassigned else rank,
            "name": row_name,
            "sales": int(row.sales),
            "share": round(100 * row.sales / total, 2) if total else None,
            "months": int(row.months),
            "latest_month": reference_label,
            "latest_sales": latest,
            "last_observation": row.last_observation.strftime("%Y-%m"),
            "last_observed_sales": int(row.last_observed_sales),
            "mom": _ratio(latest, previous),
            "yoy": _ratio(latest, same),
        }
        if dim != "vehicle":
            item["vehicles"] = int(row.vehicles)
        else:
            item.update(
                maker=row.maker,
                energy_type=row.energy_type,
                vehicle_id=row.code or None,
                ambiguous=row.vehicle in ambiguous,
                price_range=price_of.get(tuple(identity)),
            )
        items.append(item)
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
        "items": window,
        "total": len(items),
        "page": current,
        "pages": pages,
        "page_size": page_size,
    }


def overview(
    start: Optional[str] = None,
    end: Optional[str] = None,
    energy_type: Optional[str] = None,
    maker: Optional[str] = None,
    vehicle: Optional[str] = None,
) -> dict:
    snapshot = current_snapshot()
    args = {
        "start": start or None,
        "end": end or None,
        "energy_type": energy_type or None,
        "maker": maker or None,
        "vehicle": vehicle or None,
    }
    d = scoped_rows(**args, snapshot=snapshot, identify=True)
    scope = _scope(d, args)
    m = _monthly(d)
    mom, yoy = _changes(m)
    latest_sales = int(m.sales.iloc[-1]) if len(m) else 0
    # 指定车型后车系数、厂商数仍按筛选结果统计，不为匹配名称而凑成 1。
    energy = (
        d.groupby("energy_type", as_index=False)
        .agg(sales=("sales", "sum"), vehicles=("vehicle", "nunique"))
        .sort_values("sales", ascending=False)
    )
    energy_total = int(energy.sales.sum())
    return {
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
                "energy_type": row.energy_type,
                "sales": int(row.sales),
                "vehicles": int(row.vehicles),
                "share": round(100 * row.sales / energy_total, 2) if energy_total else None,
            }
            for row in energy.itertuples(index=False)
        ],
        "top_vehicles": _rank(d, "vehicle", page_size=10)["items"],
        "top_makers": _rank(d, "maker", page_size=10)["items"],
        "meta": _meta(snapshot, energy_type),
        "profile": {
            key: value
            for key, value in get_overview(snapshot=snapshot).items()
            if key in DataProfile.model_fields
        },
    }


SCOPE_FIELDS = ("start", "end", "energy_type", "maker", "vehicle")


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
    if set(scope_args) - set(SCOPE_FIELDS):
        raise HTTPException(400, "包含不支持的筛选条件")
    snapshot = _checked_snapshot(version_digest)
    d = scoped_rows(
        **scope_args,
        snapshot=snapshot,
        identify=dim == "vehicle" or bool(scope_args.get("vehicle")),
    )
    args = {key: scope_args.get(key) or None for key in SCOPE_FIELDS}
    meta = _meta(snapshot, scope_args.get("energy_type"))
    if dim == "brand":
        meta["definitions"] = {**DEFINITIONS, "brand": BRAND_DEFINITION}
    return {
        "scope": _scope(d, args),
        "dim": dim,
        "q": q,
        "sort": sort,
        "order": order,
        **_rank(d, dim, q=q, sort=sort, order=order, page=page, page_size=page_size),
        "meta": meta,
    }


def export_table(
    dim: str,
    *,
    q: str = "",
    sort: str = "sales",
    order: str = "desc",
    version_digest: Optional[str] = None,
    **scope_args,
) -> tuple[str, list[dict]]:
    """导出与页面使用同一筛选和同一排行函数，不接受分页，保证导出结果完整。"""
    if dim not in EXPORT_DIMS:
        raise HTTPException(400, "不支持的导出内容")
    if set(scope_args) - set(SCOPE_FIELDS):
        raise HTTPException(400, "包含不支持的筛选条件")
    snapshot = _checked_snapshot(version_digest)
    d = scoped_rows(**scope_args, snapshot=snapshot, identify=dim == "vehicle")
    total = int(d.sales.sum())
    if dim == "monthly":
        m = _monthly(d)
        mom, yoy = _changes(m)
        rows = [
            {"月份": month, f"销量（{UNIT}）": int(sales), "环比（%）": a, "同比（%）": b}
            for month, sales, a, b in zip(month_text(m.month), m.sales, mom, yoy)
        ]
        title = "月度销量"
    elif dim == "energy":
        energy = (
            d.groupby("energy_type", as_index=False)
            .agg(sales=("sales", "sum"), vehicles=("vehicle", "nunique"))
            .sort_values("sales", ascending=False)
        )
        rows = [
            {
                "能源类型": row.energy_type,
                f"销量（{UNIT}）": int(row.sales),
                "车系数量": int(row.vehicles),
                "市场份额（%）": 100 * row.sales / total if total else None,
            }
            for row in energy.itertuples(index=False)
        ]
        title = "能源结构"
    else:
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
            for item in _rank(d, dim, q=q, sort=sort, order=order, page_size=max(1, len(d)))[
                "items"
            ]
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
            "车型筛选": _scope_vehicle(d, scope_args) or "不限",
            f"筛选范围总销量（{UNIT}）": total,
        }
        if dim != "monthly":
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
        rows = rows[rows.maker.eq(maker)]
    if variant:
        rows = rows[rows.energy_type.eq(variant)]
    if vehicle_id is not None:
        # 空字符串明确选择缺号行，省略参数保留唯一车系中早期有号、后来缺号的完整历史。
        rows = rows[rows.vehicle_id.map(vehicle_code).eq(vehicle_code(vehicle_id))]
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
    selected = market[target].sort_values("month")
    if selected.empty:
        raise HTTPException(404, "所选时间范围没有该车型的销量记录，请调整时间范围。")

    # 从榜单进入时保留能源分列口径。未指定能源行时，合计同一身份各期的能源类型。
    keys = VEHICLE_KEYS if variant else ["vehicle", "maker", "code"]
    identity = tuple(selected.iloc[0][keys])
    monthly = market.groupby(["month", *keys]).sales.sum()
    market_totals = monthly.groupby("month").sum()
    totals = monthly.groupby(keys).sum()
    # 与默认销量榜相同，同销量按分组键的固定顺序排列。
    ranks = monthly.groupby("month").rank(method="first", ascending=False).xs(identity, level=keys)
    rank = int(totals.rank(method="first", ascending=False).at[identity])
    market_sales = int(totals.sum())
    total = int(selected.sales.sum())
    mom, yoy = _changes(selected)
    prices = _prices(selected)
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
                "month": row.month.strftime("%Y-%m"),
                "sales": int(row.sales),
                "energy_type": row.energy_type,
                "price_range": None if pd.isna(price) else price,
                "mom": a,
                "yoy": b,
                "share": round(100 * row.sales / int(base), 2) if base else None,
                "market_sales": int(base),
                "rank": int(ranks.at[row.month]),
            }
            for row, price, a, b, base in zip(
                selected.itertuples(), prices, mom, yoy, market_totals.loc[selected.month]
            )
        ],
    }
