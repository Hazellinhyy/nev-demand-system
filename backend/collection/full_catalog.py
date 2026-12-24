"""遍历汽车之家公开目录。每个编号保留独立的状态和校验信息，支持中断后继续。"""

import asyncio
import gzip
import hashlib
import json
import re
import time

import aiohttp
from lxml import html

from .autohome import CONFIG
from .oweidata import digest, now
from ..domain.param_data import catalog_map, key, load_fixture, read_clean

SALE = "https://www.autohome.com.cn/{}/sale.html"


def extract_sale(body):
    try:
        s = body.decode("utf8")
    except UnicodeDecodeError:
        s = body.decode("gb18030", errors="replace")
    tree = html.fromstring(s)
    title = tree.findtext(".//title") or ""
    if "汽车之家" not in title or "报价及图片" not in title:
        raise ValueError("未确认停售页标题 " + title[:60])
    result = []
    for row in tree.xpath('//td[@class="name_d"]/..'):
        a = row.xpath('.//td[@class="name_d"]//a[contains(@href,"/spec/")]')
        if len(a) != 1:
            raise ValueError("停售表链接异常")
        name = a[0].get("title") or a[0].text_content().strip()
        spec = re.search(r"/spec/([0-9]+)/", a[0].get("href"))[1]
        price = row.xpath('string(.//div[contains(@class,"price01")])').strip()
        result.append([spec, name, price])
    if not result and "/spec/" in s and re.search(r"/spec/\d+/", s):
        raise ValueError("未定位到停售记录")
    return {"title": title, "rows": result}


def extract_current(body):
    s = body.decode("utf-8")
    tree = html.fromstring(s)
    h = tree.xpath("string(//h1)").strip()
    if not h.endswith("参数配置"):
        raise ValueError("参数标题异常 " + tree.xpath("string(//title)")[:60])
    specs = [
        [th.get("data-spec-id"), th.xpath("string(./a)").strip()]
        for th in tree.xpath("//thead//th[@data-spec-id]")
    ]
    if not specs:
        raise ValueError("没有可读配置表")
    n = len(specs)
    count = tree.xpath("string((//thead//th)[1])").strip()
    if (
        not re.fullmatch(r"共\s*" + str(n) + r"\s*款车型", count)
        or len({q[0] for q in specs}) != n
        or any(not i.isdigit() or not v for i, v in specs)
    ):
        raise ValueError("车型数异常")
    rows = [
        [c.text_content().strip() for c in r if c.tag in ("td", "th")]
        for r in tree.xpath('//tbody/tr[th[@scope="row"]]')
    ]
    if (
        any(len(x) != n + 1 for x in rows)
        or len(rows) < 35
        or not {"厂商", "级别", "能源类型", "厂商指导价(元)"} <= {x[0] for x in rows}
    ):
        raise ValueError("参数表不完整")
    return dict(name=h[:-4].strip(), count=count, specs=specs, values=rows, year=None)


def get_ids():
    cat = catalog_map(load_fixture("catalogue"))
    src = read_clean()
    next(src)
    names = {key(re.split(r"(?:19|20)\d\d款", r[0])[0]) for r in src}
    return sorted(
        cat, key=lambda i: (key(cat[i][1]) not in names, "万" not in cat[i][-1], int(i))
    )


def save(folder, sid, data):
    tmp = folder / (sid + ".tmp")
    tmp.write_bytes(
        gzip.compress(
            json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode(),
            compresslevel=3,
        )
    )
    tmp.replace(folder / (sid + ".json.gz"))


def read(path):
    return json.loads(gzip.decompress(path.read_bytes()))


async def walk(
    kind,
    folder,
    ids,
    workers=3,
    pause=0.55,
    stop=lambda: False,
    notify=print,
    retry=False,
):
    folder.mkdir(exist_ok=True, parents=True)
    n = 0
    start = time.monotonic()
    q = asyncio.Queue()
    for sid in ids:
        path = folder / (sid + ".json.gz")
        if not path.exists() or retry and read(path).get("error"):
            q.put_nowait(sid)
    total = q.qsize()
    lock = asyncio.Lock()
    halt = asyncio.Event()
    last = 0
    statuses = {}

    async def process():
        nonlocal n, last
        while not halt.is_set() and not stop():
            try:
                sid = q.get_nowait()
            except asyncio.QueueEmpty:
                return
            async with lock:
                await asyncio.sleep(max(0, pause + last - time.monotonic()))
                if halt.is_set() or stop():
                    return
                last = time.monotonic()
            url = (SALE if kind == "sale" else CONFIG).format(sid)
            info = dict(series_id=sid, url=url, observed=now(), http=None)
            try:
                async with c.get(url, allow_redirects=False) as r:
                    info["http"] = r.status
                    if r.status in [401, 403, 429]:
                        halt.set()
                    r.raise_for_status()
                    if r.status != 200:
                        raise ValueError("非正常页面响应")
                    body = await r.read()
                    if any(
                        v in body[:3000]
                        for v in ["安全验证".encode(), "访问验证".encode()]
                    ):
                        halt.set()
                        raise ValueError("需验证")
                    info["html_sha256"] = hashlib.sha256(body).hexdigest()
                    info.update(
                        (extract_sale if kind == "sale" else extract_current)(body)
                    )
            except Exception as exc:
                info["error"] = type(exc).__name__ + " " + str(exc)[:128]
            info["sha256"] = digest(info)
            save(folder, sid, info)
            n += 1
            status = (
                info["http"]
                if info["http"] != 200
                else ("解析异常" if "error" in info else "已读")
            )
            statuses[status] = statuses.get(status, 0) + 1
            if n % 40 == 0 or n < 6 or n == total or halt.is_set():
                notify(
                    f"{now()} {kind} {n}/{total} {int(time.monotonic() - start)}s {statuses}"
                )

    async with aiohttp.ClientSession(
        trust_env=True,
        timeout=aiohttp.ClientTimeout(total=32),
        cookie_jar=aiohttp.DummyCookieJar(),
    ) as c:
        await asyncio.gather(*(process() for _ in range(workers)))
    if halt.is_set():
        notify("访问受限，本轮任务停止")
    return n
