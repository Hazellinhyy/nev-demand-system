"""读取鸥维所有车型公开排行榜。只操作日期和页码控件，不获取账号或调用付费接口。"""

import hashlib
import json
import math
import os
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TypedDict
from urllib.parse import urlsplit

SITE = "https://www.oweidata.com/carall"
TARGETS = {"2026-10": 629, "2026-05": 609}
FIELDS = ["年月", "排名", "车型", "销量", "厂商", "售价（万元）", "车型ID"]
COLUMNS = ["排名", "车型名称", "销售量(辆)", "厂商", "售价(万元)", "时间"]
EMPTY_NOTICE = "暂无符合条件的记录"
CAPTURE_FORMAT = "visible-cells-v1"
CST = timezone(timedelta(hours=8))


class PageEvidence(TypedDict):
    page: int
    start: int
    end: int
    at: str
    sha256: str
    cells: list[list[str]]
    cells_sha256: str


class _CaptureDetails(TypedDict, total=False):
    http: int | None
    chromium: str
    page_size: int
    page_count: int
    finished: str
    sha256: str
    retries: list[dict]
    capture_format: str
    columns: list[str]
    empty_notice: dict[str, str]


class SalesCapture(_CaptureDetails):
    month: str
    source: str
    started: str
    expected: int | None
    total: int | None
    pages: list[PageEvidence]
    requests: list[dict[str, int | str]]
    rows: list[list[str | int | None]]
    complete: bool
    unpublished: bool
    step: str
    error: str | None


def now():
    return datetime.now(CST).isoformat(timespec="seconds")


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def launch(p):
    options: dict[str, bool | dict[str, str]] = {"headless": True}
    proxy = os.getenv("HTTPS_PROXY") or os.getenv("https_proxy")
    if proxy:
        options["proxy"] = {"server": proxy}
    binary = os.getenv("NEV_BROWSER")
    if binary:
        return p.chromium.launch(executable_path=binary, **options)
    for kw in [{}, {"channel": "chrome"}, {"channel": "msedge"}]:
        try:
            return p.chromium.launch(**kw, **options)
        except Exception:
            continue
    if shutil.which("chromium"):
        return p.chromium.launch(executable_path=shutil.which("chromium"), **options)
    raise RuntimeError(
        "浏览器不可用，请运行 python -m playwright install chromium 或安装 Chrome / Edge"
    )


def allowed(req):
    u = urlsplit(req.url)
    if u.scheme != "https" or u.netloc != "www.oweidata.com":
        return False
    return (req.method, u.path) in {
        ("GET", "/carall"),
        ("GET", "/js/jquery.min.js"),
        ("POST", "/carall/list"),
    }


def parse_row(cells, month):
    if len(cells) != 6:
        raise ValueError("本页列数或数据为空，检查月份是否发布和页面访问权限")
    rank, name, count, maker, price, date = [x.strip() for x in cells]
    if date != f"{month[:4]}年{int(month[-2:])}月":
        raise ValueError(f"月份不符，目标 {month}，榜单显示 {date}")
    if not re.fullmatch(r"[1-9]\d*", rank) or not re.fullmatch(r"\d+|\d{1,3}(,\d{3})+", count):
        raise ValueError("排名或销量不是整数字段")
    if (
        name in ("", "-")
        or maker in ("", "-")
        or any(x.startswith(("=", "@", "+", "-")) for x in (name, maker))
    ):
        raise ValueError("车型或厂商字段异常")
    if not re.fullmatch(r"[-—]|\d+(?:\.\d+)?(?:\s*[-~–—至]\s*\d+(?:\.\d+)?)?", price):
        raise ValueError(f"价格格式需要复核 {price[:30]}")
    return [month, int(rank), name, int(count.replace(",", "")), maker, price, ""]


def validate(rows, month, total):
    if (
        type(total) is not int
        or len(rows) != total
        or not 1 <= total <= 3000
        or TARGETS.get(month, total) != total
    ):
        raise ValueError(f"{month} 整月记录数不符，获得 {len(rows)}，网页总数 {total}")
    for i, row in enumerate(rows, 1):
        if (
            len(row) != 7
            or row[:2] != [month, i]
            or type(row[1]) is not int
            or type(row[3]) is not int
            or not 0 <= row[3] <= (2**63 - 1) // total
        ):
            raise ValueError(f"第 {i} 行年月、排名或销量异常")
        if i > 1 and rows[i - 2][3] < row[3]:
            raise ValueError(f"排名 {i} 销量逆序")


def read_month(page, out, report, pause=1.5):
    """只解析浏览器实际渲染的表格。网络事件用于记录状态及等待，不读取响应里的隐藏列。"""
    month = out["month"]
    year, mo = month.split("-")
    mo = str(int(mo)) + "月"
    dialogs = []

    def handle(d):
        dialogs.append(d.message[:100])
        d.dismiss()

    page.on("dialog", handle)
    page.set_default_timeout(25000)
    resp = page.goto(SITE, wait_until="domcontentloaded", timeout=45000)
    out["http"] = resp.status if resp else None
    if page.url != SITE or not resp or not resp.ok:
        raise ValueError(f"未能打开指定榜单，HTTP {out['http']}")
    table = page.locator("#list_dt_table")
    columns = [s.strip() for s in table.locator("thead th").all_inner_texts()]
    if columns != COLUMNS:
        raise ValueError("榜单表头已变化或页面要求登录，请人工确认")
    out.update(capture_format=CAPTURE_FORMAT, columns=columns)

    def check_access():
        if page.url != SITE or dialogs:
            raise ValueError("页面重定向或弹出访问提示，已停止")
        hint = page.locator("#yearHint")
        if hint.count() and hint.is_visible() and hint.inner_text().strip():
            raise ValueError("年份选择受限，已停止：" + hint.inner_text()[:100])

    # 空榜可能没有翻页控件。等待可见结果而非 GO 按钮，并在默认月份也核对权限提示。
    def wait_result(condition, **kwargs):
        try:
            page.wait_for_function(condition, **kwargs)
        except Exception:
            # 访问提示会令表格一直不出现，不能把此类超时当作传输错误重试。
            check_access()
            raise
        check_access()

    wait_result(
        """() => document.querySelector('#list_dt_table tbody tr')
        && (!window.jQuery || window.jQuery.active === 0)"""
    )

    def navigate(action, number):
        out["step"] = f"请求第 {number} 页"
        page.wait_for_timeout(int(1000 * pause))
        with page.expect_response(
            lambda r: r.url == SITE + "/list" and r.request.method == "POST"
        ) as pending:
            action()
        r = pending.value
        out["requests"].append({"page": number, "status": r.status, "time": now()})
        if not r.ok or r.status in (401, 403, 429):
            raise ValueError(f"页面筛选或跳页失败，HTTP {r.status}，已停止")
        wait_result(
            """n => (!window.jQuery || window.jQuery.active === 0)
            && (document.querySelector('#crkCur')?.textContent.trim() === String(n)
            || (n === 1 && document.querySelector('#list_dt_table tbody .crk-empty')))""",
            arg=number,
        )

    def change(action, number):
        from .retry import transient

        try:
            navigate(action, number)
        except Exception as exc:
            if dialogs or page.url != SITE:
                raise ValueError("页面重定向或弹出访问提示，已停止") from exc
            if (
                number == 1
                or not transient(exc)
                or any(r["status"] in (401, 403, 429) for r in out["requests"])
            ):
                raise
            if re.search("验证|受限|频繁|登录", page.title()):
                raise ValueError("访问受限")
            out.setdefault("page_retries", []).append(
                dict(page=number, error=str(exc)[:160], at=now())
            )
            page.wait_for_timeout(3000)
            page.locator("#goPageNum").fill(str(number))
            navigate(action, number)

    for selector, value in [("#selYear", year), ("#selMonth", mo)]:
        select = page.locator(selector)
        if select.input_value() != value:
            change(lambda: select.select_option(value=value), 1)
    number = 1
    while True:
        out["step"] = f"校验第 {number} 页"
        if (
            page.locator("#selYear").input_value() != year
            or page.locator("#selMonth").input_value() != mo
        ):
            raise ValueError("页面更改了年月筛选，已停止")
        total = int(page.locator("#crkTotal").inner_text().strip().replace(",", ""))
        out["total"] = total if number == 1 else out["total"]
        if total == 0 and number == 1 and out["http"] == 200:
            empty = table.locator("tbody .crk-empty")
            if (
                empty.count() == 1
                and empty.is_visible()
                and EMPTY_NOTICE in empty.inner_text()
                and table.locator("tbody tr").count() == 1
                and not table.locator("tbody .crk-time").count()
            ):
                out.update(
                    unpublished=True,
                    step="该月暂无数据",
                    empty_notice={"year": year, "month": mo, "text": EMPTY_NOTICE},
                    error=None,
                )
                return
        if not 1 <= total <= 3000:
            raise ValueError(f"本月无记录或记录数异常，页面显示 {total}")
        cur = int(page.locator("#crkCur").inner_text().strip())
        if cur != number or (number > 1 and total != out["total"]):
            raise ValueError("页码或总条数发生变化")
        out["total"] = total
        meta = page.locator(".pg-info").inner_text()
        counts = list(map(int, re.findall(r"\d+", meta.replace(",", ""))))
        if (
            len(counts) != 3
            or counts[0] != total
            or not 1 <= counts[1] <= 100
            or counts[2] != math.ceil(total / counts[1])
        ):
            raise ValueError("分页条数与页面总数矛盾")
        size, pages = counts[1:]
        if number > 1 and out["page_size"] != size:
            raise ValueError("分页大小不稳定")
        out.update(page_size=size, page_count=pages)
        cells = table.locator("tbody tr").evaluate_all(
            "rs => rs.map(r => Array.from(r.cells,c=>c.innerText))"
        )
        chunk = [parse_row(c, month) for c in cells]
        start = (number - 1) * size + 1
        end = min(number * size, total)
        if [x[1] for x in chunk] != list(range(start, end + 1)):
            raise ValueError(f"第 {number} 页排名不连续或缺行，预期 {start} 到 {end}")
        out["rows"].extend(chunk)
        # 仅保留用户可见的六列文本。复核时重新解析，原始文本和标准化行分别计算摘要。
        out["pages"].append(
            dict(
                page=number,
                start=start,
                end=end,
                at=now(),
                sha256=digest(chunk),
                cells=cells,
                cells_sha256=digest(cells),
            )
        )
        report(out)
        if total != TARGETS.get(month, total):
            raise ValueError(f"网页总数 {total} 与目标 {TARGETS[month]} 不符")
        if number == pages:
            break
        number += 1
        # 首屏的“下一页”可能跳至末页。用榜单原有 GO 控件明确指定页号。
        page.locator("#goPageNum").fill(str(number))
        change(lambda: page.locator(".pg-go button").click(), number)
    validate(out["rows"], month, total)
    out.update(complete=True, step="完成", sha256=digest(out["rows"]))


def empty_capture(month: str) -> SalesCapture:
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", month):
        raise ValueError("月份格式应为 YYYY-MM")
    return SalesCapture(
        month=month,
        source=SITE,
        started=now(),
        expected=TARGETS.get(month),
        total=None,
        pages=[],
        requests=[],
        rows=[],
        complete=False,
        unpublished=False,
        step="打开网页",
        error=None,
    )


def _collect_once(month, report=lambda out: None) -> SalesCapture:
    out = empty_capture(month)
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = launch(p)
            try:
                out["chromium"] = browser.version
                ctx = browser.new_context(
                    service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai"
                )
                ctx.route(
                    "**/*",
                    lambda route: route.continue_() if allowed(route.request) else route.abort(),
                )
                page = ctx.new_page()
                read_month(page, out, report)
                ctx.close()
            finally:
                browser.close()
    except Exception as ex:
        out["complete"] = False
        out["unpublished"] = False
        out["error"] = (
            f"{out['step']} · {type(ex).__name__} · {str(ex).partition(chr(10))[0][:220]}"
        )
    out["finished"] = now()
    report(out)
    return out


def collect(month, report=lambda out: None):
    import time

    from .retry import transient

    failures = []

    def publish(x):
        x.update(retries=list(failures))
        report(x)

    out = _collect_once(month, publish)
    if not out["error"] or not transient(out["error"], out.get("http")):
        return out
    if any(r["status"] in (401, 403, 429) for r in out["requests"]):
        return out
    failures.append(
        dict(
            error=out["error"],
            step=out["step"],
            time=now(),
            pages=len(out["pages"]),
        )
    )
    time.sleep(3)
    return _collect_once(month, publish)


def save_json(path, value):
    temp = Path(str(path) + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)
