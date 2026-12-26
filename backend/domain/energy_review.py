"""只读补证。与正式分类使用相同能源字典，不将补证试算回写市场视图。"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from functools import lru_cache

import pandas as pd

from ..core.files import cached_sha256
from .energy import KNOWN_ENERGY, NEV_TYPES, series_key, stamp
from .may_reconcile import ALIASES
from .param_data import catalog_map
from .teacher_schema import BASE_DIR, key

# 源文件变更须在复核后更新指纹，不能把未核验的本机表混入补证。
SOURCES = {
    "能源证据.csv": "19318a04c9abe15d06ff74f377e09af0ccad490745877dcd53b0a62b3efad709",
    "实采参数_教师列.csv": "1a06867976b61ea68baa87ddb723aefeae3e59d42de8d1a40e5ac82df0375477",
    "实采来源索引.csv": "baaaf5ff89fefba6c5821a37bbfde8ea06f13db244db606e1e0d954363e00de9",
    "车型目录.csv": "8d5e505fee5c6f2d931de2a9d52bfeff87e02b7379b3f96941bd38f61530f24d",
    "catalogue.json": "21cab7d61938965aa5877c78e467aff22e3cc61e4f3ba2a7ea56c8bb24d2525f",
}
# 仅作名称差异的敏感性试算，逐组列出榜单厂商、目录厂商、品牌、车系白名单。
# 不用截断后缀、字符串相似度或数字编号跨来源匹配。
MAKER_CASES = (
    (
        "理想",
        "理想汽车",
        "理想汽车",
        ("理想L6", "理想L7", "理想L8", "理想L9", "理想MEGA", "理想i6", "理想i8", "理想i9"),
    ),
    ("极越汽车", "极越", "极越", ("极越01", "极越07")),
    ("LUXCEED 智界", "LUXEED 智界", "智界", ("智界R7", "智界S7", "智界V9", "智界RX")),
    (
        "长城新能源",
        "长城汽车",
        "欧拉",
        ("欧拉黑猫", "欧拉白猫", "欧拉iQ", "欧拉闪电猫", "欧拉芭蕾猫"),
    ),
)
_BY_MAKER = {
    (key(m), key(v)): (key(target), key(brand))
    for m, target, brand, names in MAKER_CASES
    for v in names
}
_MAY = set(ALIASES.values())
_NON_NEV = KNOWN_ENERGY - NEV_TYPES - {"氢燃料电池"}


def verify_files():
    for name, expected in SOURCES.items():
        if cached_sha256(BASE_DIR / name) != expected:
            raise ValueError(f"补证文件摘要不符：{name}")


@lru_cache(maxsize=1)
def supplementary():
    """在全量参数中仅取目录同号、同名、同一车系和厂商的有明确上市月记录。"""
    verify_files()
    parts = json.loads((BASE_DIR / "catalogue.json").read_text(encoding="utf-8"))
    catalogue = catalog_map(parts)
    names = defaultdict(list)
    for sid, name, brand, maker, _ in catalogue.values():
        names[key(name)].append((sid, brand, maker))
    unique = {n: entries[0] for n, entries in names.items() if len(entries) == 1}

    with (BASE_DIR / "车型目录.csv").open(encoding="utf-8-sig", newline="") as stream:
        ids = defaultdict(set)
        for r in csv.DictReader(stream):
            ids[r["配置编号"]].add((r["车系编号"], r["车型"]))
    params = pd.read_csv(
        BASE_DIR / "实采参数_教师列.csv",
        encoding="gb18030",
        dtype=str,
        keep_default_na=False,
        usecols=["车型", "厂商", "能源类型", "上市时间"],
    )
    extra = defaultdict(dict)
    with (BASE_DIR / "实采来源索引.csv").open(encoding="utf-8-sig", newline="") as stream:
        for number, (row, source) in enumerate(
            zip(params.itertuples(index=False, name=None), csv.DictReader(stream), strict=True), 2
        ):
            model, maker, energy, date = row
            if source["实采表行号"] != str(number) or model != source["车型"]:
                raise ValueError("实采来源与参数表未对齐")
            series = series_key(model)
            if series not in unique:
                continue
            sid, _, directory_maker = unique[series]
            code = source["配置编号"]
            start = stamp(date)
            if not (
                start
                and key(maker) == key(directory_maker)
                and model == source["目录同编号名称"]
                and ids[code] == {(sid, model)}
            ):
                continue
            current = extra[series, key(maker)]
            item = (start, f"实采第{number}行 #{code}")
            if energy not in current or item < current[energy]:
                current[energy] = item
    verify_files()
    return unique, dict(extra)


def _eligible(when, *bases):
    out = {}
    for basis in bases:
        for energy, (start, ref) in basis.items():
            if start <= when and (energy not in out or out[energy][0] > start):
                out[energy] = (start, ref)
    return out


def decide(row, ambiguous, published, directory, extra):
    """只处理尚未明确的行。具体动力与非新能源大类分开，歧义一律保留。"""
    when = row.month.year * 100 + row.month.month
    n, m = key(row.vehicle), key(row.maker)

    def pending(reason):
        return "pending", None, reason

    if row.energy_type not in {"未匹配", "多种能源/待核验"}:
        return pending("未注明或字典外类别，不据此判定")
    if row.vehicle in ambiguous:
        return pending("车系、厂商、编号或月内记录不唯一")
    if when <= 202605 and (row.vehicle, row.maker) in _MAY:
        return pending("涉及历史名称订正，不叠加补证")
    hit = directory.get(n)
    kind = "direct"
    if row.energy_type == "多种能源/待核验":
        kind = "group"
        if hit and key(hit[2]) != m:
            return pending("目录厂商不同，保留多种动力")
    elif not hit:
        return pending("缺少唯一车系目录依据")
    elif key(hit[2]) != m:
        if _BY_MAKER.get((m, n)) != (key(hit[2]), key(hit[1])):
            return pending("未列入限定厂商对照，不合并")
        kind = "alias"
        m = key(hit[2])
    existing = published.get((n, m), {})
    supplemental = extra.get((n, m), {})
    if kind == "direct":
        # 正式口径已有同期候选但未通过时，不允许通过补证抹掉冲突。
        if _eligible(when, existing):
            return pending("正式候选仍需核对")
        choices = _eligible(when, supplemental)
    else:
        choices = _eligible(when, existing, supplemental)
    if not choices:
        return pending("缺少当月及以前的有效证据")
    basis = " / ".join(
        f"{e} {t // 100}-{t % 100:02d} {ref}" for e, (t, ref) in sorted(choices.items())
    )
    if hit:
        basis = f"目录车系 {hit[0]} · {hit[2]} · " + basis
    found = set(choices)
    if kind == "group" and len(found) < 2:
        return pending("多动力证据未能复原")
    if found <= _NON_NEV:
        if len(found) > 1:
            return "group", "非新能源（未拆分）", basis
        if kind == "direct":
            return kind, next(iter(found)), basis
    if kind != "group" and found <= NEV_TYPES:
        return kind, next(iter(found)) if len(found) == 1 else "新能源（多种动力）", basis
    return pending("跨类别、未知或与限定名称不符，保留未定 · " + basis)
