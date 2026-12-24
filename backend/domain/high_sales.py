"""极值修订只作用于已核验的历史输入。按销量降序，量相同时沿用原序。"""

from functools import lru_cache
from ..verification.audit import ROOT, load_json
from ..collection.oweidata import digest

DIR = ROOT / "evidence/high_sales"
EXPECTED = "1e0c09a85e77305620a211bfa1c792cf7ec518b49b9a41f52ac2ce612468049c"


@lru_cache(maxsize=1)
def release():
    plan = load_json(DIR / "decisions.json")
    if digest(plan) != EXPECTED:
        raise ValueError("高值修订依据摘要不符")
    return plan


def rerank(rows, patch):
    if digest(rows) != patch["before"]:
        raise ValueError("历史月份内容已变化，拒绝错套销量修订")
    keyed = {(r[2], r[4], str(r[6])): r for r in rows}
    if len(keyed) != len(rows):
        raise ValueError("车系不唯一")
    values = {}
    delta = 0
    for edit in patch["edits"]:
        key = tuple(edit["key"])
        r = keyed.get(key)
        if not r or r[1] != edit["rank"] or r[3] != edit["old"] or key in values:
            raise ValueError("无效的销量变更")
        v = edit["new"]
        if v is not None and (type(v) is not int or v <= 0):
            raise ValueError("销量只允许正整数")
        delta += (v or 0) - r[3]
        values[key] = v
    final = []
    for key, row in keyed.items():
        n = values.get(key, row[3])
        if n is not None:
            final.append([*row[:3], n, *row[4:]])
    final.sort(key=lambda row: -row[3])
    for pos, r in enumerate(final, 1):
        r[1] = pos
    if sum(x[3] for x in final) - sum(x[3] for x in rows) != delta:
        raise ValueError("修订前后总量核对失败")
    if "after" in patch and digest(final) != patch["after"]:
        raise ValueError("修订输出与校验计划不符")
    return final


def apply(rows):
    rule = release()["months"].get(rows[0][0])
    return rerank(rows, rule) if rule else rows


def evidence_labels():
    return {
        (m, int(i)): text
        for m, p in release()["months"].items()
        for i, text in p["notes"].items()
    }
