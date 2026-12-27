"""按月应用经过核验的差异。计划只匹配固定原件，不按相似名称改写新月份。"""

from collections import defaultdict
from functools import lru_cache

import pandas as pd

from ..collection.oweidata import digest, validate
from ..core.files import file_sha256
from ..verification.audit import BASEHASH, BOOK, ROOT, history_rows, load_json
from .high_sales import apply as apply_sales
from .high_sales import evidence_labels
from .may_reconcile import repair_history
from .sales_quality import SALES_COLUMNS, import_stage

EVIDENCE = ROOT / "evidence/history_check"
PLAN_HASH = "4ed8d2d86bbb68652182c885249154944c3fd5209a7172f56c72a05a0a80b811"


@lru_cache(maxsize=1)
def plan():
    data = load_json(EVIDENCE / "plan.json")
    if digest(data) != PLAN_HASH:
        raise ValueError("历史核验规则摘要不一致，停止加载")
    return data["months"]


def check_unique(rows):
    if not rows:
        raise ValueError("空榜不可入库")
    validate(rows, rows[0][0], len(rows))
    seen = set()
    ids = set()
    for r in rows:
        ident = tuple(str(r[k] or "").strip().casefold() for k in (2, 4))
        if any(x in ("", "-", "未知厂商") for x in ident) or r[3] <= 0 or type(r[3]) is not int:
            raise ValueError(f"{r[0]} 第{r[1]}名车系、厂商或销量无效")
        if ident in seen:
            raise ValueError(f"{r[0]} 同月同厂商车型重复 {r[2]}")
        seen.add(ident)
        if r[6]:
            if str(r[6]) in ids:
                raise ValueError(f"{r[0]} 车型编号重复")
            ids.add(str(r[6]))


def execute(rows, rule=None):
    if not rule:
        check_unique(rows)
        return rows
    if digest(rows) != rule["input"]:
        raise ValueError("历史原件已变，禁止套用旧月份修订")
    changes = rule["edits"]
    out = []
    for r in rows:
        after = changes.get(str(r[1]), r)
        if after is not None:
            out.append([after[0], len(out) + 1, *after[2:]])
    check_unique(out)
    if sum(r[3] for r in out) != sum(r[3] for r in rows if r[2] and r[4]):
        raise ValueError("本月具名销量不守恒")
    if "output" in rule and digest(out) != rule["output"]:
        raise ValueError("清洗结果与核验存档不同")
    return out


def clean_month(rows):
    if not rows:
        raise ValueError("快照为空")
    before = execute(rows, plan().get(rows[0][0]))
    final = apply_sales(before)
    if final is not before:
        check_unique(final)
    return final


@lru_cache(maxsize=1)
def baseline_import():
    if file_sha256(BOOK) != BASEHASH:
        raise ValueError("教师原表与核验版本不一致")
    buckets = defaultdict(list)
    original = history_rows()
    for row in repair_history(original):
        buckets[row[0]].append(row)
    rows = tuple(tuple(r) for month in sorted(buckets) for r in clean_month(buckets[month]))
    stage = import_stage(
        "基准数据集 · 原始记录",
        "车型月度销量汇总中有对应月表的记录",
        pd.DataFrame.from_records(original, columns=SALES_COLUMNS),
        len(rows),
    )
    return rows, stage


def baseline():
    return baseline_import()[0]


@lru_cache(maxsize=1)
def notes():
    return {
        (m, int(k)): label for m, rule in plan().items() for k, label in rule["notes"].items()
    } | evidence_labels()
