"""对原表和公开榜单做逐排名核验。截图样本永远不能触发入库。"""

import csv
import hashlib
import json
import re
from collections import Counter
from functools import lru_cache
from io import StringIO
from pathlib import Path

from openpyxl import load_workbook

from .oweidata import FIELDS, SITE, TARGETS, digest, validate

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "evidence" / "live"
RAW = ROOT / "data" / "raw"
BOOK = RAW / "monthly_vehicle_sales.xlsx"
BASEHASH = "64ba1f070cad43db45c2786d34e82c0af1d510603947f649a8994b2976b7813d"


def filehash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_sheet(sheet):
    it = sheet.values
    if list(next(it)[:7]) != FIELDS:
        raise ValueError(f"{sheet.title} 的列名或顺序发生变化")
    return [[v if v is not None else "" for v in row[:7]] for row in it]


@lru_cache(maxsize=1)
def teacher():
    book = load_workbook(BOOK, read_only=True, data_only=True)
    try:
        rows = read_sheet(book["2026-05"])
        validate(rows, "2026-05", 609)
        return rows
    finally:
        book.close()


def csv_data(rows):
    s = StringIO(newline="")
    csv.writer(s).writerows(rows)
    return s.getvalue().encode("utf-8-sig")


def price_key(s):
    return re.sub(r"\s+", "", str(s)).translate(str.maketrans("—–~至", "----"))


def compare(rows, baseline=None):
    baseline = teacher() if baseline is None else baseline
    actual = {r[1]: r for r in rows}
    if len(actual) != len(rows) or any(r[0] != "2026-05" for r in rows):
        raise ValueError("五月数据存在重复排名或月份错位")
    details = []
    missing = price = core = exact = ids = same_sales = 0
    for ref in baseline:
        got = actual.pop(ref[1], None)
        if got is None:
            missing += 1
            details.append(ref + [""] * 7 + ["网页未取得"])
            continue
        diff = [
            FIELDS[i]
            for i in range(7)
            if (
                (price_key(got[i]) != price_key(ref[i])) if i == 5 else got[i] != ref[i]
            )
        ]
        core += int(not any(x in diff for x in FIELDS[:5]))
        exact += int(not diff)
        same_sales += int(got[3] == ref[3])
        price += int(FIELDS[5] in diff)
        ids += int(FIELDS[6] in diff)
        details.append(ref + got + ["、".join(diff) or "一致"])
    for v in actual.values():
        details.append([""] * 7 + v + ["网页多出排名"])
    return {
        "baseline": len(baseline),
        "retrieved": len(rows),
        "missing": missing,
        "extra": len(actual),
        "sales_equal": same_sales,
        "core_equal": core,
        "price_diff": price,
        "id_diff": ids,
        "all_equal": exact,
        "details": details,
    }


def comparison_csv(result):
    return csv_data(
        [["原表" + f for f in FIELDS] + ["网页" + f for f in FIELDS] + ["差异字段"]]
        + result["details"]
    )


def check_source(snap, month):
    if (
        not snap
        or not snap.get("complete")
        or snap["source"] != SITE
        or snap["month"] != month
        or snap.get("error")
    ):
        raise ValueError(f"{month} 采集未完成")
    rows = snap["rows"]
    validate(rows, month, snap["total"])
    if snap["sha256"] != digest(rows) or snap["http"] != 200:
        raise ValueError("数据摘要或页面响应异常")
    end = 0
    for n, p in enumerate(snap["pages"], 1):
        if (
            p["page"] != n
            or p["start"] != end + 1
            or p["end"] != min(n * snap["page_size"], len(rows))
        ):
            raise ValueError("页码或排名中断")
        if digest(rows[end : p["end"]]) != p["sha256"]:
            raise ValueError("分页数据摘要不一致")
        end = p["end"]
    if end != len(rows) or len(snap["pages"]) != snap["page_count"]:
        raise ValueError("缺少分页凭据")


def acceptance(october, may):
    result = compare(may["rows"] if may else [])
    result.pop("details")
    result.update(passed=False, exact_pass=False, reason="等待两个月的在线核验")
    try:
        for snap, month in zip([october, may], TARGETS):
            check_source(snap, month)
        if result["core_equal"] != 609 or result["extra"] or result["missing"]:
            raise ValueError("5 月年月、排名、车型、销量、厂商未全部一致")
        result.update(
            passed=True,
            exact_pass=result["all_equal"] == 609,
            reason="销量五字段核验通过"
            if result["all_equal"] != 609
            else "五月七列核验通过",
        )
    except (KeyError, ValueError) as e:
        result["reason"] = str(e)
    return result


def stats(snap):
    rows = snap["rows"]
    repeated = Counter((r[2], r[4]) for r in rows)
    return dict(
        month=snap["month"],
        count=len(rows),
        total=snap["total"],
        pages=len(snap["pages"]),
        sales=sum(r[3] for r in rows),
        repeated=sum(n - 1 for n in repeated.values() if n > 1),
        complete=snap["complete"],
        last=snap.get("finished"),
        error=snap.get("error"),
        sha256=snap.get("sha256"),
        observed=snap.get("started"),
    )


def match_models(rows):
    """逐车型一对一配对。同销量的行可调序。先消耗相同排名，再消耗剩余相同键。"""
    ref = teacher()
    by_rank = {r[1]: r for r in rows}
    pairs = {}
    key = lambda r: (r[0], r[2], r[4], r[3])
    for r in ref:
        got = by_rank.get(r[1])
        if got and key(got) == key(r):
            pairs[r[1]] = by_rank.pop(r[1])
    for r in ref:
        if r[1] not in pairs:
            idx = next((n for n, v in by_rank.items() if key(v) == key(r)), None)
            if idx is not None:
                pairs[r[1]] = by_rank.pop(idx)
    result = []
    for r in ref:
        match = pairs.get(r[1])
        if match:
            status = "原排名相同" if r[1] == match[1] else "同销量调序"
        else:
            status = "原表待核"
        result.append(r + (match or [""] * 7) + [status])
    result.extend([[""] * 7 + v + ["网页待核"] for v in by_rank.values()])
    return result


def history_rows():
    book = load_workbook(BOOK, read_only=True, data_only=True)
    try:
        months = set(book.sheetnames[1:])
        return [r for r in read_sheet(book.worksheets[0]) if r[0] in months]
    finally:
        book.close()
