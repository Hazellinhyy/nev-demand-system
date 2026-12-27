"""按品牌读取车型报价页的在售目录，不把经销商的询价占位当作价格。"""

import asyncio
import hashlib
import re
import string
from typing import TypedDict

import aiohttp
from lxml import html

from .full_catalog import read, save
from .oweidata import digest, now


class _BrandPage(TypedDict, total=False):
    url: str
    observed: str
    http: int | None
    title: str
    more: list[str]
    rows: list[list]
    sold_redirect: str
    html_sha256: str
    sha256: str
    error: str


def letters(body):
    try:
        s = body.decode("utf-8")
    except UnicodeDecodeError:
        s = body.decode("gb18030", errors="replace")
    tree = html.fromstring(s)
    rows = []
    for dl in tree.xpath("//dl[@id]"):
        bid = dl.get("id")
        ss = dl.xpath('.//li[starts-with(@id,"s")]/@id')
        if bid.isdigit() and ss:
            rows.append(
                [
                    bid,
                    dl.xpath("string(.//dt)").strip(),
                    [i[1:] for i in ss if i[1:].isdigit()],
                ]
            )
    if not rows:
        raise ValueError("无品牌列表")
    return rows


def brands(body):
    try:
        s = body.decode("utf-8")
    except UnicodeDecodeError:
        s = body.decode("gb18030", errors="replace")
    tree = html.fromstring(s)
    rows = []
    title = tree.findtext(".//title") or ""
    if "汽车之家" not in title or "报价" not in title:
        raise ValueError("页面标题异常 " + title[:45])
    for block in tree.xpath('//div[starts-with(@id,"divSpecList")]'):
        sid = block.get("id")[11:]
        if not sid.isdigit():
            continue
        for row in block.xpath('.//ul[@class="interval01-list"]/li[@data-value]'):
            # 部分旧页面标签嵌套，按最近的车系分组，并与询价按钮上的车系号交叉核对。
            if row.xpath('ancestor::div[starts-with(@id,"divSpecList")][1]/@id') != [
                "divSpecList" + sid
            ]:
                continue
            spec = row.get("data-value")
            declared = row.xpath('.//a[@id="dp' + spec + '"]/@data-value') if spec.isdigit() else []
            real = declared[0] if declared and declared[0].isdigit() else sid
            trim = row.xpath(
                'string(.//div[@class="interval01-list-cars-infor"]/p[1]/a[1])'
            ).strip()
            price = row.xpath('string(.//div[@class="interval01-list-guidance"])').strip()
            if spec.isdigit() and trim:
                rows.append([real, spec, trim, price])
    more = [
        u
        for u in tree.xpath('//a[contains(.,"下一页")]/@href')
        if re.fullmatch(r"/price/brand-\d+-0-0-\d+.html", u)
    ]
    return rows, title, more


def url(k: str) -> str:
    if len(k) == 1 and k.isalpha():
        return f"https://www.autohome.com.cn/grade/carhtml/{k}.html"
    bid, pg = k.split("_")
    if not (bid.isdigit() and pg.isdigit()):
        raise ValueError(k)
    return (
        f"https://car.autohome.com.cn/price/brand-{bid}"
        + (f"-0-0-{pg}" if pg != "1" else "")
        + ".html"
    )


async def fetch_brands(folder, notify=print, stop=lambda: False, retry=False, pause=0.42):
    folder.mkdir(exist_ok=True, parents=True)
    guard = asyncio.Lock()
    halted = False
    complete = 0

    async def get(k) -> _BrandPage:
        nonlocal complete, halted
        if halted or stop():
            return {}
        p = folder / (k + ".json.gz")
        if p.exists():
            d = read(p)
            if not retry or not d.get("error") or d.get("http") in (301, 302, 404, 410):
                return d
        async with guard:
            if halted or stop():
                return {}
            await asyncio.sleep(pause)
        request_url = url(k)
        data = _BrandPage(url=request_url, observed=now(), http=None)
        rows = []
        try:
            async with c.get(request_url, allow_redirects=False) as r:
                data["http"] = r.status
                if r.status in (401, 403, 429):
                    halted = True
                if r.status == 302:
                    from urllib.parse import urlsplit

                    target = urlsplit(r.headers.get("Location", ""))
                    if (
                        target.hostname in ("car.autohome.com.cn", None)
                        and target.path == "/price/brand-" + k.split("_")[0] + "-0-3-1.html"
                    ):
                        data.update(rows=[], more=[], sold_redirect=target.path)
                        data["sha256"] = digest(data)
                        save(folder, k, data)
                        complete += 1
                        return data
                if r.status != 200:
                    raise ValueError("HTTP " + str(r.status))
                body = await r.read()
                if any(v.encode() in body[:3000] for v in ("安全验证", "访问验证")):
                    halted = True
                    raise ValueError("需验证")
            data["html_sha256"] = hashlib.sha256(body).hexdigest()
            if k.isalpha():
                rows = letters(body)
            else:
                rows, data["title"], data["more"] = brands(body)
            data["rows"] = rows
        except Exception as e:
            data["error"] = str(e)[:100]
        data["sha256"] = digest(data)
        save(folder, k, data)
        complete += 1
        if complete % 20 == 0 or complete < 6:
            notify(f"{now()} {complete} {k} {len(rows)} " + str(data.get("error", "")))
        return data

    async def work():
        while pending and not halted and not stop():
            k = pending.pop(0)
            data = await get(k)
            if k.isalpha():
                bids.update(x[0] for x in data.get("rows", []))
            else:
                for u in data.get("more", []):
                    m = re.fullmatch(r"/price/brand-(\d+)-0-0-(\d+).html", u)
                    if m and int(m[2]) > int(k.split("_")[1]) and m[1] == k.split("_")[0]:
                        pending.append(m[1] + "_" + m[2])

    async with aiohttp.ClientSession(
        trust_env=True,
        timeout=aiohttp.ClientTimeout(total=32),
        cookie_jar=aiohttp.DummyCookieJar(),
    ) as c:
        bids = set()
        pending = list(string.ascii_uppercase)
        await asyncio.gather(work(), work(), work())
        notify(f"待查询品牌 {len(bids)}")
        pending = [i + "_1" for i in sorted(bids, key=int)]
        await asyncio.gather(work(), work(), work())
        if halted:
            notify("访问受限，停止采集")
        notify(f"本次读取 {complete} 个目录页")
