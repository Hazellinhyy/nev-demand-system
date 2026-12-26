"""对原表和公开榜单做逐排名核验。截图样本永远不能触发入库。"""

import csv
import json
import re
from collections import Counter
from datetime import datetime
from functools import lru_cache
from io import StringIO

from openpyxl import load_workbook

from ..collection.oweidata import (
    CAPTURE_FORMAT,
    COLUMNS,
    CST,
    EMPTY_NOTICE,
    FIELDS,
    SITE,
    TARGETS,
    digest,
    parse_row,
    validate,
)
from ..core.config import ROOT

BUNDLE = ROOT / "evidence" / "live"
RAW = ROOT / "data" / "raw"
BOOK = RAW / "monthly_vehicle_sales.xlsx"
BASEHASH = "64ba1f070cad43db45c2786d34e82c0af1d510603947f649a8994b2976b7813d"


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
            if ((price_key(got[i]) != price_key(ref[i])) if i == 5 else got[i] != ref[i])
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
        or snap.get("complete") is not True
        or snap["source"] != SITE
        or snap["month"] != month
        or snap.get("error")
    ):
        raise ValueError(f"{month} 采集未完成")
    rows = snap["rows"]
    validate(rows, month, snap["total"])
    if snap["sha256"] != digest(rows) or snap["http"] != 200:
        raise ValueError("数据摘要或页面响应异常")
    size = snap["page_size"]
    if (
        type(size) is not int
        or not 1 <= size <= 100
        or type(snap["page_count"]) is not int
        or snap["page_count"] != (len(rows) + size - 1) // size
        or snap.get("unpublished")
    ):
        raise ValueError("分页大小、数量或发布标记异常")
    rendered = _check_capture(snap)
    end = 0
    for n, p in enumerate(snap["pages"], 1):
        if (
            any(type(p[k]) is not int for k in ("page", "start", "end"))
            or p["page"] != n
            or p["start"] != end + 1
            or p["end"] != min(n * snap["page_size"], len(rows))
        ):
            raise ValueError("页码或排名中断")
        if digest(rows[end : p["end"]]) != p["sha256"]:
            raise ValueError("分页数据摘要不一致")
        if rendered:
            cells = p.get("cells")
            if (
                not isinstance(cells, list)
                or any(not isinstance(r, list) for r in cells)
                or digest(cells) != p.get("cells_sha256")
            ):
                raise ValueError(f"第 {n} 页可见文本摘要不一致")
            if [parse_row(row, month) for row in cells] != rows[end : p["end"]]:
                raise ValueError(f"第 {n} 页可见文本与销量记录不一致")
        end = p["end"]
    if end != len(rows) or len(snap["pages"]) != snap["page_count"]:
        raise ValueError("缺少分页凭据")


def _check_capture(snap):
    """旧版快照只有行摘要，新版还需按可见表格复算。"""
    if any(r.get("status") in (401, 403, 429) for r in snap.get("requests", [])):
        raise ValueError("抓取过程收到访问限制，无法核验")
    if not any(k in snap for k in ("capture_format", "columns", "empty_notice")) and not any(
        "cells" in p or "cells_sha256" in p for p in snap["pages"]
    ):
        return False
    if snap.get("capture_format") != CAPTURE_FORMAT or snap.get("columns") != COLUMNS:
        raise ValueError("采集格式或可见表头不符")
    # 首屏可能直接随网页展示。后续页必须都有成功请求，允许传输异常后的同页重试。
    last_status = {}
    pages = max(len(snap["pages"]), 1)
    for request in snap["requests"]:
        page, status = request["page"], request["status"]
        if type(page) is not int or not 1 <= page <= pages or type(status) is not int:
            raise ValueError("分页请求记录格式异常")
        last_status[page] = status
    if any(last_status.get(n, 200 if n == 1 else None) != 200 for n in range(1, pages + 1)):
        raise ValueError("缺少成功的分页请求凭据")
    return True


def _capture_time(value: object) -> datetime:
    try:
        if not isinstance(value, str):
            raise ValueError
        instant = datetime.fromisoformat(
            value.removesuffix("Z") + ("+00:00" if value.endswith("Z") else "")
        )
        if instant.tzinfo is None:
            raise ValueError
        return instant.astimezone(CST)
    except (OverflowError, ValueError) as exc:
        raise ValueError("采集凭据的日期无效或缺少时区") from exc


def _check_timeline(snap: dict, month: str) -> None:
    """销量行摘要不包含时间。复核时另查请求、页面取证与采集区间的先后。"""
    start, end = _capture_time(snap.get("started")), _capture_time(snap.get("finished"))
    if end < start or end > datetime.now(CST):
        raise ValueError("采集起止时间倒置或晚于本机时间，请核对采集设备时钟")
    if month >= start.strftime("%Y-%m"):
        raise ValueError("采集时目标月份尚未结束")
    previous = start
    page_times = []
    for page in snap["pages"]:
        at = _capture_time(page.get("at"))
        if not previous <= at <= end:
            raise ValueError("页面取证时间倒置或超出采集区间")
        page_times.append(at)
        previous = at
    # 首屏可能随网页直接返回。空榜只有请求，没有实际数据页。
    previous = start
    for request in snap.get("requests", []):
        at = _capture_time(request.get("time"))
        page = request.get("page")
        if type(page) is not int or not 1 <= page <= max(1, len(page_times)):
            raise ValueError("分页请求记录格式异常")
        lower = page_times[page - 2] if page > 1 else start
        upper = page_times[page - 1] if page_times else end
        if not max(previous, lower) <= at <= upper:
            raise ValueError("请求时间与页面取证顺序不符")
        previous = at


def verify_snapshot(snap: dict, month: str) -> dict:
    """按目标月离线核验来源、整月和分页证据。该操作不发布数据。"""
    observed = snap.get("finished") or snap.get("started")
    result = {
        "month": month,
        "source": SITE if snap.get("source") == SITE else "",
        "observed_at": observed if isinstance(observed, str) else None,
        "row_count": len(snap["rows"]) if isinstance(snap.get("rows"), list) else 0,
        "page_count": len(snap["pages"]) if isinstance(snap.get("pages"), list) else 0,
        "sha256": None,
        "sales": None,
        "evidence": "none",
        "status": "failed",
    }
    try:
        if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", month):
            raise ValueError("快照月份无效")
        if snap.get("month") != month or snap.get("source") != SITE:
            raise ValueError("快照来源或月份不符")
        _check_timeline(snap, month)
        if snap.get("unpublished"):
            if (
                snap.get("http") != 200
                or snap.get("error")
                or snap.get("complete") is not False
                or snap.get("total") != 0
                or snap.get("rows") != []
                or snap.get("pages") != []
                or snap.get("sha256")
            ):
                raise ValueError("空榜凭据不一致")
            rendered = _check_capture(snap)
            if rendered and snap.get("empty_notice") != {
                "year": month[:4],
                "month": str(int(month[5:])) + "月",
                "text": EMPTY_NOTICE,
            }:
                raise ValueError("月份选择或空榜提示不一致")
            return {
                **result,
                "status": "unpublished",
                "evidence": "empty_notice" if rendered else "none",
                "message": "该月网页明确显示暂无记录，未计入销量。"
                if rendered
                else "旧快照记录为空榜，未留存提示原文，未计入销量。",
            }
        check_source(snap, month)
        rendered = bool(snap.get("capture_format"))
        return {
            **result,
            "status": "verified",
            "evidence": "visible_cells" if rendered else "row_hashes",
            "sales": sum(row[3] for row in snap["rows"]),
            "sha256": snap["sha256"],
            "message": (
                "逐页可见文本复算、排名及整月摘要一致。"
                if rendered
                else "旧快照的排名、分页及整月摘要一致，未留存可见文本。"
            ),
        }
    except ValueError as exc:
        return {**result, "message": str(exc)[:220]}
    except (KeyError, TypeError, IndexError, AttributeError):
        return {**result, "message": "快照缺少必要凭据或字段格式不正确。"}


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
            reason="销量五字段核验通过" if result["all_equal"] != 609 else "五月七列核验通过",
        )
    except (KeyError, ValueError) as e:
        result["reason"] = str(e)
    return result


def stats(snap, month=None):
    # 库中月份与快照原文独立核对，避免错月或中断记录在摘要里显示为正式销量。
    target = snap.get("month", "") if month is None else month
    result = verify_snapshot(snap, target)
    complete = result["status"] == "verified"
    repeated = Counter((r[2], r[4]) for r in snap["rows"]) if complete else Counter()
    return dict(
        month=target,
        count=result["row_count"],
        total=snap.get("total"),
        pages=result["page_count"],
        sales=result["sales"],
        repeated=sum(n - 1 for n in repeated.values() if n > 1) if complete else None,
        complete=complete,
        last=snap.get("finished"),
        error=snap.get("error") or (result["message"] if result["status"] == "failed" else None),
        sha256=result["sha256"],
        observed=snap.get("started"),
    )


def match_models(rows):
    """逐车型一对一配对。同销量的行可调序。先消耗相同排名，再消耗剩余相同键。"""
    ref = teacher()
    by_rank = {r[1]: r for r in rows}
    pairs = {}

    def key(r):
        return r[0], r[2], r[4], r[3]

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
