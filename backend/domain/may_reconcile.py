"""5 月固化核对。原始对比始终用原件，分析和正式导出共用同一修订规则。"""

from collections import Counter
from functools import lru_cache

from ..core.files import file_sha256
from ..verification.audit import BASEHASH, BOOK, BUNDLE, check_source, load_json, teacher
from ..collection.oweidata import digest, validate

MAY = "2026-05"
APR = "2026-04"
EVIDENCE = BUNDLE.parent / "may"
SNAP_HASH = {
    APR: "72b8bc67575d827e23894d0b810a3abc1ffeb018d375c68711f4a6017f58d8ab",
    MAY: "0b69576fa1b08bb977df59f93726ad31a2b596a2636b29f5efb0bfb4371d0ed1",
}
# 仅限核对过的车型和厂商组合，用于车系统计。不是通用厂商改名规则。
ALIASES = {
    **{
        ("AION " + k, "广汽埃安"): ("AION " + k, "埃安")
        for k in ["i60", "N60", "RT", "UT", "V", "Y", "S"]
    },
    ("魏牌 高山", "长城汽车"): ("魏牌 高山新能源", "长城汽车"),
    ("欧拉5", "长城新能源"): ("欧拉5 EV", "长城汽车"),
    ("欧拉好猫", "长城新能源"): ("欧拉好猫", "长城汽车"),
    ("e爱丽舍", "东风新能源"): ("e爱丽舍", "神龙汽车"),
    ("问道V9", "北汽新能源"): ("极狐问道V9", "北汽新能源"),
    ("星纪元 ES", "星途"): ("星途ES", "星途"),
    ("红旗国耀", "一汽红旗"): ("红旗金葵花国耀", "一汽红旗"),
}
OLD_NAMES = {a[0]: b[0] for a, b in ALIASES.items() if a[0] != b[0]}


def pair(row):
    return row[2], row[4]


def independent(snap):
    """按样式提取的文本与位置解析逐行验证。绝不引用教师表决定网页值。"""
    m = snap["month"]
    check_source(snap, m)
    if len(snap["pages"]) != len(snap["display"]):
        raise ValueError("网页留存页数不一致")
    rows = []
    for page, cols in zip(snap["pages"], snap["display"]):
        columns = [cols[k] for k in ("rank", "name", "num", "text", "price", "time")]
        if any(len(c) != page["end"] - page["start"] + 1 for c in columns):
            raise ValueError("网页列长度不一致")
        for r, n, q, b, p, t in zip(*columns):
            if t != f"{m[:4]}年{int(m[5:])}月":
                raise ValueError("月份错误")
            rows.append([m, int(r), n, int(q.replace(",", "")), b, p, ""])
    if rows != snap["rows"] or digest(rows) != SNAP_HASH[m]:
        raise ValueError("页面可见字段与复验版本不符")
    return rows


def prepare(ref, web):
    """仅在独立复核后的两个固定版本上处理并列，返回修订表与原表去向。"""
    validate(ref, MAY, 609)
    validate(web, MAY, 609)
    if any(a[3] != b[3] for a, b in zip(ref, web)):
        raise ValueError("排名对应的销量不一致")
    old = Counter((pair(r), r[3]) for r in ref)
    new = Counter((pair(r), r[3]) for r in web)
    if len(old) != 608 or len(new) != 609 or len(set(map(pair, web))) != 609:
        raise ValueError("本次证据不再符合五月核验条件")
    result = []
    moves = {}
    seen = set()
    for a, b in zip(ref, web):
        ra = a[1]
        if a == b:
            result.append(a.copy())
        elif a[3] == 1:
            # 不按同排名强行配对。优先消耗第 600 名原位，剩余同名同厂同价的 8 行各只用一次。
            hits = [x for x in web if x[3] == 1 and x[2:] == a[2:] and x[1] != 600]
            if len(hits) == 1:
                moves[ra] = hits[0][1]
            elif not (
                ra == 603 and a[2:] == ref[599][2:] and a[2] == "大众ID.7 VIZZION"
            ):
                raise ValueError("未识别的并列差异")
            result.append(b.copy())
        else:
            if pair(a) != pair(b):
                if ALIASES.get(pair(a)) != pair(b) or pair(a) in seen:
                    raise ValueError("车系对照超出已核验清单")
                seen.add(pair(a))
            # 所有已配对的车型沿用教师价格。网页价单列，不能凭采集时间倒推 5 月售价。
            result.append([*b[:5], a[5], a[6]])
    if (
        seen != set(ALIASES)
        or set(moves) != set(range(601, 610)) - {603}
        or set(moves.values()) != set(range(601, 610)) - {607}
    ):
        raise ValueError("同销量去向不唯一")
    if web[606][2:5] != ["比亚迪e2", 1, "比亚迪"] or ref[599] != web[599]:
        raise ValueError("并列组缺项未复现")
    if sum(x[3] for x in result) != 1522225 or any(
        x[:5] != w[:5] for x, w in zip(result, web)
    ):
        raise ValueError("五月修订后未守恒")
    return result, moves


@lru_cache(maxsize=1)
def certificate():
    if file_sha256(BOOK) != BASEHASH:
        raise ValueError("教师原始工作簿摘要变化")
    snap = load_json(BUNDLE / "2026-05.json")
    check_source(snap, MAY)
    web = independent(load_json(EVIDENCE / "2026-05_独立复采.json"))
    if web != snap["rows"]:
        raise ValueError("两次网页快照不同")
    rows, moves = prepare(teacher(), web)
    return tuple(map(tuple, rows)), moves


def same_allocation(rows):
    """销量向量相同仍可能错配。在并列组内允许重新排序，不允许车型增减。"""

    def groups(items):
        return Counter((r[0], *ALIASES.get(pair(r), pair(r)), r[3]) for r in items)

    return groups(rows) == groups(certificate()[0])


def repair_history(rows):
    raw = [r for r in rows if r[0] == MAY]
    if raw != teacher():
        raise ValueError("工作簿汇总表和五月分表不一致")
    revised = certificate()[0]
    return [list(revised[r[1] - 1]) if r[0] == MAY else r for r in rows]


def repair_frame(sales):
    """只变更五月的 23 个位置。保留原件作为差异证据。"""
    indices = sales.index[sales.month.eq("2026-05-01")]
    cells = ["vehicle", "maker", "price_range"]
    if len(indices) != 609:
        raise ValueError("五月原表不完整")
    for i, a, b in zip(indices, teacher(), certificate()[0]):
        if (
            sales.at[i, "rank"] != a[1]
            or sales.at[i, "vehicle"] != a[2]
            or sales.at[i, "sales"] != a[3]
            or sales.at[i, "maker"] != a[4]
            or sales.at[i, "price_range"] != a[5]
        ):
            raise ValueError("汇总页与月表未对齐")
        if tuple(a) != b:
            sales.loc[i, cells] = [b[2], b[4], b[5]]


def boundary_duplicates(snap):
    """发现同一销量在相邻页重复车系时返回排名，不推测被挤掉的是哪款车。"""
    first = {}
    out = []
    size = snap["page_size"]
    for row in snap["rows"]:
        key = (pair(row), row[3])
        rank = row[1]
        if key in first and (first[key] - 1) // size != (rank - 1) // size:
            out.append((first[key], rank))
        first[key] = rank
    return out
