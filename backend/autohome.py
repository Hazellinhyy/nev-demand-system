"""汽车之家公开车系目录及参数表。只读取页面显示的表格，未使用登录信息。"""

import re
import string
import time
from contextlib import contextmanager
from urllib.parse import urlsplit

from .oweidata import digest, launch, now

INDEX = "https://www.autohome.com.cn/grade/carhtml/{}.html"
CONFIG = "https://ai.autohome.com.cn/series/{}/params"


class Restricted(RuntimeError):
    pass


def permit(req):
    u = urlsplit(req.url)
    if u.scheme != "https" or req.method != "GET":
        return False
    if req.resource_type == "document":
        return not u.query and (
            (
                u.netloc == "www.autohome.com.cn"
                and bool(re.fullmatch(r"/grade/carhtml/[A-Z]\.html", u.path))
            )
            or (
                u.netloc == "ai.autohome.com.cn"
                and bool(re.fullmatch(r"/series/\d+/params", u.path))
            )
        )
    return False


@contextmanager
def session():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = launch(p)
        try:
            ctx = b.new_context(
                locale="zh-CN", service_workers="block", timezone_id="Asia/Shanghai"
            )
            ctx.route(
                "**/*", lambda r: r.continue_() if permit(r.request) else r.abort()
            )
            page = ctx.new_page()
            page.set_default_timeout(20000)
            yield page
            ctx.close()
        finally:
            b.close()


def open_public(page, url):
    from .retry import transient

    try:
        _open_once(page, url)
    except Exception as exc:
        if isinstance(exc, Restricted) or not transient(exc):
            raise
        time.sleep(3)
        _open_once(page, url)


def _open_once(page, url):
    time.sleep(1.25)
    res = page.goto(url, wait_until="domcontentloaded", timeout=45000)
    if res is None or res.status in (401, 403, 429) or page.url != url:
        raise Restricted("访问受限或重定向，已停止本轮任务")
    if not res.ok:
        raise ValueError(f"页面 HTTP {res.status}")
    if re.search("安全验证|访问验证|验证码|访问过于频繁", page.title()):
        raise Restricted("页面要求验证，已停止任务")


def catalogue_part(page, letter):
    if letter not in string.ascii_uppercase or len(letter) != 1:
        raise ValueError("无效目录")
    url = INDEX.format(letter)
    open_public(page, url)
    entries = page.locator('dl dd li[id^="s"] h4 a').evaluate_all("""aa=>aa.map(a=>{
    let li=a.closest('li'), bar=li.parentNode.previousElementSibling;
    return [li.id.slice(1),a.innerText.trim(),li.closest('dl').querySelector('dt').innerText.trim(),
         bar?.textContent.trim()||'',li.querySelector('a.red')?.textContent.trim()||'']
    })""")
    unique = {r[0]: r for r in entries if re.fullmatch("[0-9]+", r[0]) and r[1]}
    rows = list(unique.values())
    return dict(letter=letter, url=url, at=now(), rows=rows, sha256=digest(rows))


def catalogue(page, progress=lambda x: None):
    parts = []
    for letter in string.ascii_uppercase:
        try:
            part = catalogue_part(page, letter)
        except Restricted:
            raise
        except Exception as e:
            part = {
                "letter": letter,
                "url": INDEX.format(letter),
                "at": now(),
                "error": str(e)[:120],
                "rows": [],
            }
        parts.append(part)
        progress(parts)
    return parts


def fetch(page, series_id):
    """在售页直读公开可见的表格。历史对照仅离线读取已留档的年款。"""
    sid = str(series_id)
    if not re.fullmatch("[1-9][0-9]{0,6}", sid):
        raise ValueError("车系编号需为正整数")
    url = CONFIG.format(sid)
    open_public(page, url)
    header = page.locator("h1").first.inner_text().strip()
    if not header.endswith("参数配置"):
        raise ValueError("缺少车系名称")
    name = header[:-4].strip()
    table = page.locator("table:has(thead th[data-spec-id])")
    if table.count() != 1:
        raise ValueError("未找到唯一配置表，停止写入")
    result = table.evaluate("""table=>({
      count:table.querySelector("thead th").innerText.trim(),
      specs:[...table.querySelectorAll("thead th[data-spec-id]")].map(h=>[h.dataset.specId,h.querySelector("a").innerText.trim()]),
      values:[...table.querySelectorAll("tbody tr")].filter(r=>r.querySelector('th[scope="row"]')).map(r=>[r.querySelector("th").innerText.trim(),...[...r.querySelectorAll("td")].map(c=>c.innerText.trim())])
    })""")
    n = len(result["specs"])
    if not n or not re.fullmatch(r"共\s*" + str(n) + r"\s*款车型", result["count"]):
        raise ValueError("车型数与页面表头不一致")
    if len({a for a, b in result["specs"]}) != n or any(
        not a.isdigit() or not b for a, b in result["specs"]
    ):
        raise ValueError("配置编号重复或名称为空")
    if len(result["values"]) < 35 or any(len(row) != n + 1 for row in result["values"]):
        raise ValueError("参数列不完整")
    if not set(["厂商", "能源类型", "级别", "厂商指导价(元)"]) <= {
        r[0] for r in result["values"]
    }:
        raise ValueError("参数表字段改变")
    result.update(
        series_id=sid, name=name, url=url, year=None, observed=now(), http=200
    )
    result["sha256"] = digest(result)
    return result


def verify(data):
    if digest({k: v for k, v in data.items() if k != "sha256"}) != data[
        "sha256"
    ] or data["url"] != (
        (
            "https://car.autohome.com.cn/config/series/{}.html"
            if data.get("catalog_source") == "public_series"
            else CONFIG
        ).format(data["series_id"])
    ):
        raise ValueError("参数快照摘要或网址不符")
