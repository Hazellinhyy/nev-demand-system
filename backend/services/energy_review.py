"""按市场快照重新核对能源支持材料。只用于试算，复用只读口径和导出筛选。"""

from __future__ import annotations

from functools import lru_cache

from fastapi import HTTPException

from ..collection.oweidata import digest
from ..core.config import DATA
from ..core.database import db_conn
from ..domain.energy import KNOWN_ENERGY, NEV_TYPES, timelines
from ..domain.energy_review import GAPS, MAKER_CASES, SOURCES, decide, supplementary, verify_files
from ..domain.sales_quality import percent
from ..repositories.snapshot_repository import get_active_autohome_specs
from . import market_service as market

KINDS = {
    "direct": "同名同厂",
    "alias": "限定别名",
    "group": "仅判定非新能源",
    "pending": "仍待核验",
}
AMOUNTS = (
    "matched",
    "direct",
    "alias",
    "group",
    "pending",
    "nev_sales",
    "direct_nev_sales",
    "alias_nev_sales",
)


@lru_cache(maxsize=2)
def _review(snapshot: market.MarketSnapshot):
    approved = []
    if snapshot.approved_specs:
        with db_conn() as c:
            approved = get_active_autohome_specs(c)
        if (
            len(approved) != snapshot.approved_specs
            or digest([r["fingerprint"] for r in approved]) != snapshot.spec_digest
        ):
            raise HTTPException(409, "配置已更新，请刷新质量页后重试")
        if any(
            digest([r["series_id"], r["spec_id"], r["fields"]]) != r["fingerprint"]
            for r in approved
        ):
            raise ValueError("配置记录与摘要不符")
    published = timelines(market.get_specs_df(), approved)
    directory, extra, locations = supplementary()
    data = snapshot.sales.loc[
        :, ["vehicle", "maker", "vehicle_id", "rank", "month", "sales", "energy_type"]
    ].copy()
    ambiguous, _ = market.vehicle_identity(data)
    data["matched"] = data.energy_type.isin(KNOWN_ENERGY)
    data["kind"] = "matched"
    data["proposed"] = None
    data["evidence"] = ""
    data["gap"] = ""
    data["trace"] = ""
    absent = ~data.matched
    decisions = [
        decide(row, ambiguous, published, directory, extra, locations)
        for row in data.loc[absent].itertuples()
    ]
    if decisions:
        data.loc[absent, ["kind", "proposed", "evidence", "gap", "trace"]] = decisions
    data["month"] = data.month.dt.strftime("%Y-%m")
    data["vehicle_id"] = data.vehicle_id.map(market.vehicle_code)
    for kind in KINDS:
        data[kind] = data.kind.eq(kind)
    data["nev_sales"] = data.sales.where(data.energy_type.isin(NEV_TYPES), 0)
    for kind in ("direct", "alias"):
        data[kind + "_nev_sales"] = data.sales.where(data[kind] & data.proposed.isin(NEV_TYPES), 0)
    # 补证摘要还绑定实际逐行判定。规则更改后旧导出不会冒用新的证据。
    review_digest = digest([snapshot.version_digest, SOURCES, MAKER_CASES, GAPS, decisions])
    return data, review_digest


def _totals(sums, n):
    matched = int(sums["matched"])
    direct = matched + int(sums["direct"])
    aliases = direct + int(sums["alias"])
    return dict(
        rows=n,
        **{k: int(sums[k]) for k in ("sales", *AMOUNTS)},
        matched_rate=percent(matched, n),
        direct_rate=percent(direct, n),
        alias_rate=percent(aliases, n),
        direction_rate=percent(aliases + int(sums["group"]), n),
    )


def energy_review(
    *,
    version_digest,
    review_digest=None,
    q="",
    start=None,
    end=None,
    kind="all",
    gap="",
    sort="sales",
    order="desc",
    page=1,
    page_size=10,
    fmt="json",
):
    snapshot = market.current_snapshot()
    if snapshot.version_digest != version_digest:
        raise HTTPException(409, "市场版本已改变，请刷新质量页后重新核对")
    if start and end and start > end:
        raise HTTPException(400, "开始月不能晚于结束月")
    if gap and (kind != "pending" or gap not in GAPS):
        raise HTTPException(400, "请选择待核验类别和有效的待核验原因")
    if not market.is_using_teacher() or market.SPECS_PATH != DATA / "autohome_vehicle_specs.csv":
        raise HTTPException(400, "补证只适用于与内置核验资料配套的销量和配置表")
    try:
        verify_files()
        scoped, fingerprint = _review(snapshot)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        raise HTTPException(
            503, "能源补证文件缺失、摘要不符或结构异常，请恢复完整资料。正式数据未更改。"
        ) from exc
    if review_digest and review_digest != fingerprint:
        raise HTTPException(409, "补证规则已改变，请重新核对")
    q = q.strip()
    if start:
        scoped = scoped.loc[scoped.month.ge(start)]
    if end:
        scoped = scoped.loc[scoped.month.le(end)]
    if q:
        scoped = scoped.loc[
            scoped.vehicle.str.contains(q, case=False, regex=False)
            | scoped.maker.str.contains(q, case=False, regex=False)
        ]
    fields = ["sales", *AMOUNTS]
    months = scoped.groupby("month")
    totals = months[fields].sum()
    sizes = months.size().to_dict()
    monthly = [{"month": m, **_totals(s, int(sizes[m]))} for m, s in totals.iterrows()]
    summary = _totals(totals.sum(), len(scoped))
    # 原因构成始终针对整个选定时间与关键词范围，不随明细翻页或原因筛选改变。
    gaps = [
        {"key": k, "label": GAPS[str(k)], "rows": len(group), "sales": int(group.sales.sum())}
        for k, group in scoped.loc[scoped.pending].groupby("gap")
    ]
    gaps.sort(key=lambda item: item["sales"], reverse=True)
    records = scoped.loc[~scoped.matched if kind == "all" else scoped[kind]]
    if gap:
        records = records.loc[records.gap.eq(gap)]
    count = len(records)
    page = min(page, max(1, (count + page_size - 1) // page_size))
    records = records.sort_values(sort, ascending=order == "asc", kind="stable")
    if fmt == "json":
        records = records.iloc[(page - 1) * page_size : page * page_size]
    elif fmt == "monthly.csv":
        records = records.iloc[:0]
    items = records.loc[
        :,
        [
            "month",
            "vehicle",
            "maker",
            "vehicle_id",
            "rank",
            "sales",
            "energy_type",
            "kind",
            "proposed",
            "evidence",
            "gap",
            "trace",
        ],
    ].to_dict("records")
    return dict(
        version_key=snapshot.version_key,
        version_digest=version_digest,
        review_digest=fingerprint,
        sources=SOURCES,
        summary=summary,
        gaps=gaps,
        monthly=monthly,
        total=count,
        page=page,
        page_size=page_size,
        items=items,
    )


def export_rows(result, fmt, q, start, end, kind, gap=""):
    meta = {
        "版本摘要": result["version_digest"],
        "补证试算摘要": result["review_digest"],
        "检索": q.strip() or "不限",
        "起月": start or "不限",
        "止月": end or "不限",
    }
    if fmt == "monthly.csv":
        return [
            {
                "月份": m["month"],
                "销量记录": m["rows"],
                "全样本销量（辆）": m["sales"],
                "正式已识别行数": m["matched"],
                "同名同厂补证行数": m["direct"],
                "限定别名行数": m["alias"],
                "仅判定非新能源行数": m["group"],
                "仍待核验行数": m["pending"],
                "正式新能源（辆）": m["nev_sales"],
                "同名同厂新增新能源（辆）": m["direct_nev_sales"],
                "别名假设新增新能源（辆）": m["alias_nev_sales"],
                "正式覆盖率（%）": m["matched_rate"],
                "直接补证后（%）": m["direct_rate"],
                "再含别名（%）": m["alias_rate"],
                "含大类归属（%）": m["direction_rate"],
                **meta,
            }
            for m in result["monthly"]
        ]
    return [
        {
            "月份": r["month"],
            "月榜排名": r["rank"],
            "车系": r["vehicle"],
            "厂商": r["maker"],
            "车型编号": r["vehicle_id"],
            "销量（辆）": r["sales"],
            "原能源": r["energy_type"],
            "补证类别": KINDS[r["kind"]],
            "试算能源": r["proposed"] or "",
            "依据": r["evidence"],
            "待核验原因": GAPS.get(r["gap"], ""),
            "来源定位": r["trace"],
            "类别筛选": KINDS.get(kind, "全部"),
            "原因筛选": GAPS.get(gap, "不限"),
            "范围内全部销量记录行数": result["summary"]["rows"],
            "范围内待核验行数": result["summary"]["pending"],
            **meta,
        }
        for r in result["items"]
    ]
