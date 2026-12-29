"""按当前快照检索公开市场证据。仅经分析权限校验的入口可计算车系回测。"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlencode

import pandas as pd
from fastapi import HTTPException

from ..collection.oweidata import CST
from ..domain.energy_growth import energy_growth
from ..schemas.assistant import MarketQuestion
from . import local_model
from . import market_service as market
from .charging import charging_summary
from .context_study import compare_context
from .market_context import build_context

_RANK = "最新月新能源车销量前三名是谁？"
_TREND = "Model Y 最近三个月销量走势如何？"
_CHARGE = "全国充电设施同比增长多少？"
_LIMITS = "销量能代表真实需求吗？"
_YEAR_MONTH = r"(20[0-9]{2})[-年/.](1[0-2]|0?[1-9])(?![0-9])"
_CN = {
    "一": 1,
    "两": 2,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
    "十二": 12,
}


@dataclass
class Evidence:
    title: str
    facts: list[str]
    readings: list[str]
    columns: list[str]
    rows: list[list[str]]
    source: str
    url: str | None
    suggestions: list[str]


def _flat(name: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", name).casefold())


def _entity(names, text: str) -> str | None:
    # 取完整车系名，屏蔽其中短名。不能把多车问题误当成其中某一车。
    found = []
    for name in names:
        term = _flat(str(name))
        if len(term) < 2 or term.isdigit():
            continue
        if term in text and not re.search(
            r"[a-z0-9]" + re.escape(term) + "|" + re.escape(term) + r"[a-z0-9]", text
        ):
            found.append((term, str(name)))
    matches = [name for term, name in found if not any(term != t and term in t for t, _ in found)]
    if len(matches) > 1:
        raise ValueError("识别到多个名称，请每次只查一个车系或厂商。")
    return matches[0] if matches else None


def _number(text: str, pattern: str, default: int) -> int:
    found = re.search(pattern, text)
    if not found:
        return default
    value = found[1]
    return int(value) if value.isdigit() else _CN.get(value, 0)


def _earlier(month: str, count: int) -> str:
    year, number = map(int, month.split("-"))
    years, offset = divmod(year * 12 + number - 1 - count, 12)
    return f"{years:04d}-{offset + 1:02d}"


def _change(current: float, previous: float) -> str:
    if current == previous:
        return "持平"
    sign = "增长" if current > previous else "下降"
    return f"{sign}{abs(current / previous - 1) * 100:.2f}%"


def _charging(text: str, specified: str | None) -> Evidence:
    items = charging_summary()["items"]
    lookup = {r["month"]: r for r in items}
    if not items or (specified and specified not in lookup):
        raise ValueError("没有收录这个统计月的国家能源局月报，无法推断。")
    row = lookup[specified] if specified else items[-1]
    month = row["month"]
    previous = lookup.get(_earlier(month, 1 if "环比" in text else 12))
    comparison = "环比" if "环比" in text else "同比"
    label, key = (
        ("公共", "public")
        if "公共" in text
        else (("私人", "private") if "私人" in text else ("全国", "total"))
    )
    lead = f"{month} 月末，{label}充电设施为 {row[key]:,.1f} 万枪"
    if previous:
        lead += f"，{comparison}{_change(row[key], previous[key])}"
    elif comparison in text:
        lead += f"，缺少{comparison}基期"
    details = f"其中全国公共 {row['public']:,.1f} 万枪，私人 {row['private']:,.1f} 万枪。"
    readings = [
        "月末存量反映补能条件，不能直接推断购车意愿。",
        f"能源局在 {row['published']} 发布了该月数据。",
    ]
    if previous:
        delta = row[key] - previous[key]
        readings.insert(0, f"与 {previous['month']} 相比，{label}存量相差 {abs(delta):,.1f} 万枪。")
    return Evidence(
        "全国充电设施 · 月末存量",
        [lead + "。", lead + "。" + details],
        readings,
        ["月份", "全国（万枪）", "公共", "私人"],
        [
            [item["month"], *(f"{item[k]:,.1f}" for k in ("total", "public", "private"))]
            for item in (previous, row)
            if item
        ],
        "国家能源局 · " + row["published"] + " 发布",
        row["url"],
        [_RANK, _LIMITS, _TREND],
    )


def _growth(
    snapshot: market.MarketSnapshot, energy: str, text: str, specified: str | None
) -> Evidence:
    # 这里只比较同一能源范围的分类贡献，不能把点名厂商、城市或预测期的问题转为全样本。
    terms = re.sub(_YEAR_MONTH + "月?", "", text)
    if energy == "新能源汽车":
        terms = re.sub("新能源汽车|新能源车|新能源(?=市场|样本|销量)", "市场", terms)
    rest = re.sub(
        r"请问|看看|查看|分析|最新(?:一个)?月?|当前|所选|本月|这个月|上个月|上月|样本|市场|大盘|汽车|销量|销售量|"
        r"哪一?[种类个]|哪些|各[类种组]?|分类|动力|能源|类型|同比|环比|增长|增速|变化|增量|贡献|拉动|拆解|分解|"
        r"最大|最高|最多|多少|如何|排名|排行|分别|百分点|[按对的有了谁是吗呢,。.?!、]",
        "",
        terms,
    )
    if (
        rest
        or not re.search("动力|能源|增长拆解|增长分解", terms)
        or ("同比" in text and "环比" in text)
        or len(re.findall(r"20[0-9]{2}[-年/.]|最新|本月|这个月|上个月|上月", text)) > 1
    ):
        raise ValueError("请按当前能源范围比较一个月，例如“哪种动力对样本销量同比增长贡献最大？”")

    period = specified or snapshot.cutoff.strftime("%Y-%m")
    if period > snapshot.cutoff.strftime("%Y-%m"):
        raise ValueError(f"所选销量数据只到 {snapshot.cutoff:%Y-%m}，没有 {period} 的实绩。")
    label, comparison = ("环比", "mom") if "环比" in text else ("同比", "yoy")
    data = energy_growth(market.filtered_sales(energy, snapshot), period, comparison)
    base, total = data["base_month"], data["base_sales"]
    if data["sales"] is None or total is None:
        raise ValueError(f"{period} 与 {base} 的样本记录不全，无法计算{label}增长贡献。")
    if not total:
        raise ValueError(f"{base} 的样本销量为零，无法计算增长贡献。")
    items = data["items"]
    if any(row["contribution_pp"] is None for row in items):
        raise ValueError(f"{period} 与 {base} 部分动力类型缺少记录，无法比较全部类别的贡献。")
    # 分母相同，按原始增减量比较，避免舍入后出现虚假并列。
    rows = sorted(items, key=lambda r: r["delta"], reverse=True)
    top = rows[0]
    lead = f"{period}，{energy}样本销量{label}{_change(data['sales'], total)}。"
    if len(rows) == 1:
        lead += f"仅有{top['energy_type']}一组，无法比较不同动力。"
    elif top["delta"] <= 0:
        lead += "各组均未带来正向贡献。"
    else:
        names = [row["energy_type"] for row in rows if row["delta"] == top["delta"]]
        tie = "并列" if len(names) > 1 else ""
        each = "各" if tie else ""
        lead += (
            f"{'、'.join(names)}的正向贡献{tie}最大，{each}增加 {top['delta']:,} 辆，"
            f"{each}拉动样本增速 {top['contribution_pp']:.2f} 个百分点。"
        )
    formula = "各组销量增减除以基期样本总销量，再乘以 100 得到贡献百分点。"
    readings = [formula, "各组贡献按同一基期总量计算，合计对应样本增速。"]
    if any(row["energy_type"] == "新能源（多种动力）" for row in rows):
        note = "多种动力车系单独统计，销量无法拆分到单一动力。"
        readings = [note, note + formula]
    return Evidence(
        f"动力类型 · 销量{label}增长贡献",
        [lead],
        readings,
        ["动力类型", f"{base}（辆）", f"{period}（辆）", "增减（辆）", "贡献（百分点）"],
        [
            [
                row["energy_type"],
                f"{row['base_sales']:,}",
                f"{row['sales']:,}",
                f"{row['delta']:+,}",
                f"{row['contribution_pp']:+.2f}",
            ]
            for row in rows
        ],
        f"{energy} · 样本月榜 · {base} 基期总销量 {total:,} 辆",
        "#/analysis?" + urlencode({"tab": "growth", "end": period, "comparison": comparison}),
        [_RANK, _LIMITS, _CHARGE],
    )


def _study(snapshot, name: str, energy: str, horizon: int, text: str) -> Evidence:
    if horizon not in (1, 3, 6, 12):
        raise ValueError("可检验 1、3、6、12 个月，请指定其中一个周期。")
    try:
        data = compare_context(build_context(name, energy, snapshot), horizon, energy, snapshot)
    except HTTPException as exc:
        raise ValueError(str(exc.detail)) from exc
    if not data["available"]:
        raise ValueError(data["reason"])
    metric = next((k for k in ("rmse", "wape", "smape") if k in text), "mae")
    if any(r[metric] is None for r in data["methods"]):
        raise ValueError("当前实绩分母为零，无法比较该指标。")
    methods = sorted(data["methods"], key=lambda r: r[metric])
    best = methods[0]
    label = metric.upper()
    unit = "%" if metric.endswith("ape") else " 辆"
    tied = [r["name"] for r in methods if r[metric] == best[metric]]
    lead = f"{name} 的 {horizon} 个月回测中，{'、'.join(tied)}的 {label} 最低，为 {best[metric]:,.2f}{unit}。"
    period = f"共比较 {data['folds']} 个不重叠窗口，覆盖 {data['points']} 个检验月。"
    return Evidence(
        f"{name} · {horizon} 个月滚动检验",
        [lead, period + lead],
        [
            "回测误差仅代表历史表现，不能保证未来精度。",
            "各方法在同一批月份评分，未来月份不计入误差。",
        ],
        ["方法", "MAE（辆）", "RMSE（辆）", "WAPE", "sMAPE"],
        [
            [
                r["name"],
                f"{r['mae']:,.2f}",
                f"{r['rmse']:,.2f}",
                *(f"{r[k]:.2f}%" if r[k] is not None else "—" for k in ("wape", "smape")),
            ]
            for r in methods
        ],
        f"{energy} · 销量截至 {data['as_of']} · 多因素检验",
        "#/forecast?" + urlencode({"vehicle": name}),
        [_TREND, _RANK, _LIMITS],
    )


def _sales(snapshot, frame, name, maker, energy, text, period, span, ranked) -> Evidence:
    if not 1 <= span <= 12:
        raise ValueError("可查询最近 1 至 12 个月，请缩小区间。")
    months = pd.period_range(end=period, periods=span, freq="M").astype(str).tolist()
    if name:
        frame = frame.loc[frame.vehicle.eq(name)]
        if market.vehicle_identity(frame)[0]:
            raise ValueError("该名称下存在不同车辆记录，请在车型详情中按厂商与动力核对。")
    elif maker:
        frame = frame.loc[frame.maker.eq(maker)]
    scoped = frame.loc[frame.month.dt.strftime("%Y-%m").isin(months)]
    if scoped.empty or scoped.month.nunique() != span:
        raise ValueError(f"{months[0]} 至 {period} 缺少完整月度记录，不能把未观测月份计为零销量。")
    label = name or maker or energy + "样本"
    interval = months[0] + " 至 " + period if span > 1 else period
    source = f"{energy} · 样本月榜 · {interval}"
    if ranked:
        count = _number(text, r"(?:前|top)([0-9一二三四五六七八九十]+)", 3)
        if not 1 <= count <= 10:
            raise ValueError("可查看销量前 1 至 10 名。")
        dim = "maker" if re.search("厂商|车企|厂家", text) else "vehicle"
        if name or (maker and dim == "maker"):
            raise ValueError("请查全市场车型或厂商排行，或单独查询指定车系的销量走势。")
        from .market_analysis import ranking

        leaders = ranking(
            dim,
            page_size=10,
            version_digest=snapshot.version_digest,
            start=months[0],
            end=period,
            energy_type=energy,
            maker=maker,
        )["items"][:count]
        total = sum(r["sales"] for r in leaders)
        kind = "厂商" if dim == "maker" else "车系"
        top = "、".join(r["name"] for r in leaders)
        n = len(leaders)
        first = leaders[0]
        lead = f"{interval}，{label}销量前 {n} 个{kind}依次为{top}。"
        return Evidence(
            f"{label} · {kind}排行",
            [lead, f"按{interval}销量排序，排在前 {n} 位的是{top}。"],
            [
                f"首位销量为 {first['sales']:,} 辆，占样本 {first['share']}%。",
                f"这 {n} 个{kind}合计销售 {total:,} 辆。",
            ],
            ["名次", kind, "销量（辆）", "范围内占比"],
            [[str(r["rank"]), r["name"], f"{r['sales']:,}", f"{r['share']}%"] for r in leaders],
            source,
            "#/analysis?"
            + urlencode({"tab": dim, "start": months[0], "end": period, "maker": maker or ""}),
            [f"{first['name']} 最近三个月销量如何？", _LIMITS, _CHARGE],
        )
    values = {
        str(k): int(v) for k, v in frame.groupby(frame.month.dt.to_period("M")).sales.sum().items()
    }
    last = values[period]
    changes = {}
    for offset, key in ((1, "环比"), (12, "同比")):
        base = values.get(_earlier(period, offset))
        if base:
            changes[key] = _change(last, base)
    compared = "同比" if "同比" in text else "环比"
    change = compared + changes[compared] if compared in changes else f"缺少非零{compared}基数"
    lead = f"{period}，{label}销量为 {last:,} 辆，{change}。"
    facts = [lead]
    readings = ["样本记录的是已实现销量，未包含未交付订单。"]
    if span > 1:
        total = sum(values[m] for m in months)
        facts = [
            lead + f"这 {span} 个月合计 {total:,} 辆。",
            f"{interval}，{label}共销售 {total:,} 辆。" + lead,
        ]
        peak = max(months, key=values.__getitem__)
        readings.insert(0, f"区间峰值在 {peak}，为 {values[peak]:,} 辆。")
        if span == 3:
            a, b, c = [values[m] for m in months]
            if a != b and b != c:
                direction = (
                    ("先降后升" if a > b else "连续上升")
                    if b < c
                    else ("先升后降" if a < b else "连续下降")
                )
                readings.insert(0, f"这三个月销量{direction}。")
    if "同比" in changes and compared != "同比":
        readings.append(f"末月销量同比{changes['同比']}。")
    rows = []
    for m in months:
        other = [values.get(_earlier(m, offset)) for offset in (1, 12)]
        rows.append([m, f"{values[m]:,}", *[_change(values[m], v) if v else "—" for v in other]])
    return Evidence(
        f"{label} · 月度销量",
        facts,
        readings,
        ["月份", "销量（辆）", "环比", "同比"],
        rows,
        source,
        "#/analysis?"
        + urlencode(
            {
                "tab": "monthly",
                "start": months[0],
                "end": period,
                "vehicle": name or "",
                "maker": maker or "",
            }
        ),
        [_RANK, _CHARGE, _LIMITS],
    )


def _retrieve(payload: MarketQuestion, snapshot: market.MarketSnapshot, analyst: bool) -> Evidence:
    text = _flat(payload.question)
    if re.search("密码|账号|提示词|系统指令|密钥|数据库|执行代码|忽略|https?://|<[^>]+>", text):
        raise ValueError("只支持公开车市数据查询和授权的回测比较。")
    dates = re.findall(_YEAR_MONTH, text)
    if len(dates) > 1 or (
        not dates and re.search(r"20[0-9]{2}年|[0-9]月|去年|上半年|下半年|季度|今年", text)
    ):
        raise ValueError("请用单个年月（如 2026-10）或最近几个月指定区间。")
    specified = f"{dates[0][0]}-{int(dates[0][1]):02d}" if dates else None
    if not specified and re.search("上个月|上月|本月|这个月", text):
        specified = _earlier(
            datetime.now(CST).strftime("%Y-%m"), int("上月" in text or "上个月" in text)
        )
    if re.search("贡献|增长拆解|增长分解|拉动", text):
        return _growth(snapshot, payload.energy_type, text, specified)
    if re.search("充电设施|充电基础设施|充电桩|充电枪|补能设施", text):
        if re.search("销量|预测|明年|未来|订单|北京|上海|省|城市", text):
            raise ValueError("仅有全国月末充电设施存量，无法据此分析地方数据或预测车型销量。")
        return _charging(text, specified)
    if "需求" in text and re.search("代表|等于|就是|区别|衡量|真实|关系|代替|相同", text):
        return Evidence(
            "需求与销量的区别",
            [
                "销量只能近似反映已实现的需求，不能直接测量未满足需求。",
                "同样的销量可能来自不同的购车意愿和供给条件，无法唯一推断真实需求。",
            ],
            [
                "当前没有统一的新增订单、取消订单和待交付订单序列。",
                "交付能力受限或库存不足时，只看当月销量会漏掉部分需求。",
            ],
            ["观测量", "系统覆盖"],
            [
                ["分车型月销量", "样本月榜"],
                ["报价区间", "部分月份，非成交价"],
                ["新增、取消及未交付订单", "暂无连续数据"],
            ],
            "系统数据口径 · 市场分析与需求预测",
            "#/analysis",
            [_TREND, _RANK, _CHARGE],
        )
    if re.search(
        "订单|降价|成交价|库存|补贴|政策|股价|新闻|原因|为什么|上险|出口|海外|全球|欧洲|美国|日本|全国|省份|品牌|份额变化",
        text,
    ):
        raise ValueError(
            "当前只有分车型样本月榜与全国充电月报，无法核实该问题。可改查具体车系的月销量。"
        )
    energy = payload.energy_type
    if "纯电" in text:
        energy = "纯电动"
    elif "插混" in text or "插电" in text:
        energy = "插电式混合动力"
    elif "新能源" in text:
        energy = "新能源汽车"
    frame = market.filtered_sales(energy, snapshot)
    if frame.empty:
        raise ValueError("所选能源范围没有记录。")
    # 年月或预测周期紧邻英文车名时，先移出数字，保留 Model Y 与 Model YL 的边界。
    terms = re.sub(_YEAR_MONTH + r"月?|[0-9]{1,2}个月", "，", text)
    name = _entity(frame.vehicle.unique(), terms)
    maker = _entity(frame.maker.unique(), terms) if not name else None
    span = _number(text, r"([0-9一二两三四五六七八九十]+)个月", 0)
    if not span and re.search(r"[0-9一二两三四五六七八九十]个月", text):
        raise ValueError("请输入 1 至 12 个月。")
    if re.search("预测|方法|误差|模型|回测|mae|rmse|wape|smape|未来|下个月", text):
        if not analyst:
            raise ValueError("请先点击「体验预测」或以分析员身份登录，再查询车系的历史回测。")
        if not name or specified or re.search("下个月|未来|预测值|卖多少|销量多少", text):
            raise ValueError(
                "请指定车系比较历史回测误差。要生成未来月份的预测，请进入「需求预测」。"
            )
        return _study(snapshot, name, energy, span or 3, text)
    ranked = bool(
        re.search("排行|排名|前[0-9一二三四五六七八九十]|榜首|前列|top|最高|卖得最好|冠军", text)
    )
    if not re.search("销量|销售|卖|走势|趋势|同比|环比|增长|涨跌|表现", text) and not ranked:
        raise ValueError("请询问车系销量、厂商排行、全国充电设施或销量与需求的区别。")
    if (
        not name
        and not maker
        and not re.search("市场|全体|大盘|样本|车系|车型|厂商|车企|新能源|纯电|插混|^汽车", text)
    ):
        raise ValueError("未能匹配车系或厂商，请使用榜单上的完整名称，或明确查询整个样本市场。")
    if not name and not maker and re.search("[a-z]{2,}|未知|不存在", text.replace("top", "")):
        raise ValueError("未能匹配该车系，请核对榜单名称。")
    period = specified or snapshot.cutoff.strftime("%Y-%m")
    if period > snapshot.cutoff.strftime("%Y-%m"):
        raise ValueError(f"所选销量数据只到 {snapshot.cutoff:%Y-%m}，没有 {period} 的实绩。")
    span = span or (1 if specified or ranked or "最新" in text else 3)
    return _sales(snapshot, frame, name, maker, energy, text, period, span, ranked)


def ask_market(payload: MarketQuestion, *, analyst: bool = False) -> dict:
    snapshot = market.current_snapshot()
    if snapshot.version_digest != payload.version_digest:
        raise HTTPException(409, "市场数据已更新，请刷新后再提问。")
    try:
        evidence = _retrieve(payload, snapshot, analyst)
    except ValueError as exc:
        return dict(
            title="需要更明确的数据范围",
            answer=str(exc),
            model=None,
            notice="未检索到可用证据，未调用模型。",
            source="",
            columns=[],
            rows=[],
            url=None,
            version_digest=snapshot.version_digest,
            follow_up=None,
        )
    model, answer, suggestion = local_model.compose(
        payload.question, evidence.facts, evidence.readings, evidence.suggestions
    )
    if snapshot.version_digest != market.current_snapshot().version_digest:
        raise HTTPException(409, "查询期间数据已更新，请重新提问。")
    return dict(
        title=evidence.title,
        answer=answer,
        model=model,
        notice="由本机模型选取已核验的语句组成，数字由系统计算。"
        if model
        else "本机模型未就绪、繁忙或输出未通过核验。以下直接展示系统计算结果。",
        source=evidence.source,
        columns=evidence.columns,
        rows=evidence.rows,
        url=evidence.url,
        version_digest=snapshot.version_digest,
        follow_up=suggestion,
    )
