"""单篇行业月报采集。仅解析指定来源的公开 HTML，不跟随重定向或页面内链接。"""

from __future__ import annotations

import asyncio
import hashlib
import re
import ssl
from datetime import date, datetime, timedelta, timezone

import aiohttp
import certifi
from lxml import etree, html

_LIMIT = 2 * 1024 * 1024
_ARTICLES = {
    "battery": (
        r"https://www\.ne-time\.cn/web/article/[0-9]+",
        r"https://www\.yicai\.com/brief/[0-9]+\.html",
    ),
    "structure": (
        r"https://(?:www\.)?cada\.cn/Trends/info_91_[0-9]+\.html",
        r"https://www\.cpcaauto\.com/newslist\.php\?id=[0-9]+&types=csjd",
    ),
    "industry": (
        r"https://(?:www|wap)\.miit\.gov\.cn/(?:jgsj/zbys/qcgy|gxsj/tjfx/zbgy/qc)"
        r"/art/20[0-9]{2}/art_[a-f0-9]{32}\.html",
    ),
}
_NUMBER = r"([0-9]{1,5}(?:\.[0-9]{1,4})?)"
_CARS = r"(?:达到|达|为)?" + _NUMBER + r"万辆"
_ENERGY = r"(?:达到|达|为)?" + _NUMBER + r"GWh"


async def _fetch(url: str) -> bytes:
    context = ssl.create_default_context()
    context.load_verify_locations(certifi.where())
    timeout = aiohttp.ClientTimeout(total=12, connect=5, sock_read=6)
    headers = {
        "Accept-Encoding": "identity",
        "User-Agent": "NEV-Demand/1.0 (local academic monthly report verification)",
    }
    try:
        async with aiohttp.ClientSession(
            timeout=timeout,
            headers=headers,
            auto_decompress=False,
            cookie_jar=aiohttp.DummyCookieJar(),
        ) as session:
            async with session.get(url, ssl=context, allow_redirects=False) as response:
                if response.status != 200:
                    raise ValueError(f"网页请求未通过，HTTP {response.status}，已停止")
                if response.content_type not in {"text/html", "application/xhtml+xml"}:
                    raise ValueError("仅支持 HTML 月报文章")
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise ValueError("网页返回了不支持的压缩格式")
                if (response.content_length or 0) > _LIMIT:
                    raise ValueError("网页超过 2 MiB 限制")
                buf = bytearray()
                async for block in response.content.iter_chunked(65536):
                    buf.extend(block)
                    if len(buf) > _LIMIT:
                        raise ValueError("网页超过 2 MiB 限制")
                return bytes(buf)
    except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as exc:
        raise ValueError(f"来源受限、连接超时或访问失败（{type(exc).__name__}）") from exc


def _published(doc) -> str | None:
    for stamp in doc.xpath(
        '//meta[@name="PubDate" or @property="article:published_time"]/@content'
    ):
        try:
            moment = datetime.fromisoformat(stamp.strip().replace("Z", "+00:00"))
            if moment.tzinfo:
                moment = moment.astimezone(timezone(timedelta(hours=8)))
            return moment.date().isoformat()
        except ValueError:
            continue
    summary = " ".join(doc.itertext())[:5500]
    match = re.search(
        r"(?:发布时间|时间|更新于)\s*[:：]\s*(20\d\d)[/-](\d{1,2})[/-](\d{1,2})", summary
    )
    if not match:
        match = re.fullmatch(r"(20\d\d)/(\d{1,2})/(\d{1,2})", doc.xpath("string(//h1)").strip())
    if match:
        return date(*map(int, match.groups())).isoformat()
    return None


def _one(text: str, pattern: str, label: str) -> float:
    values = {float(x) for x in re.findall(pattern, text, flags=re.IGNORECASE)}
    if len(values) != 1:
        raise ValueError(f"{label}缺失、单位不符或出现冲突")
    return values.pop()


def _battery(text: str, period: str) -> dict:
    pattern = period + r"(?:国内|我国|中国)动力电池装车量" + _ENERGY
    total = _one(text, pattern, "国内单月装车量（GWh）")
    # 快讯标题和正文可能重复给出同一个总量，只读取其后对应的当月分项。
    segment = "。".join(
        re.split(r"累计|[0-9]{1,2}月", text[m.end() : m.end() + 450], maxsplit=1)[0]
        for m in re.finditer(pattern, text, flags=re.IGNORECASE)
    )
    lfp = _one(segment, r"磷酸铁锂(?:动力)?电池装车量" + _ENERGY, "磷酸铁锂装车量（GWh）")
    ncm = _one(segment, r"三元(?:锂)?(?:动力)?电池装车量" + _ENERGY, "三元装车量（GWh）")
    if total <= 0 or lfp + ncm > total + 0.11:
        raise ValueError("装车量分项与总量冲突")
    return dict(total=total, lfp=lfp, ncm=ncm)


def _industry(text: str, period: str) -> dict:
    if "中国汽车工业协会" not in text:
        raise ValueError("未能确认中汽协统计来源")
    suffix = r"产销分别完成" + _NUMBER + r"万辆(?:和|、)" + _NUMBER + r"万辆"

    def pair(label):
        values = {
            tuple(map(float, p)) for p in re.findall(period + "(?:我国)?" + label + suffix, text)
        }
        if len(values) != 1:
            raise ValueError(f"{label}单月产销（万辆）缺失或冲突")
        return values.pop()

    _, auto = pair("汽车")
    production, nev = pair("新能源汽车")
    if auto <= 0 or auto < nev:
        raise ValueError("新能源汽车销量超过汽车总量或总量无效")
    return dict(auto=auto, nev=nev, production=production)


def _passenger(text: str, period: str) -> tuple[dict, dict]:
    auto = _one(text, period + r"全国乘用车厂商批发(?:销量)?" + _CARS, "乘用车批发总量（万辆）")
    nev = _one(text, period + r"新能源乘用车批发销量" + _CARS, "新能源乘用车批发量（万辆）")
    production = _one(text, period + r"新能源乘用车生产" + _CARS, "新能源乘用车生产量（万辆）")
    share = _one(
        text, period + r"新能源车厂商批发渗透率(?:为|达)?" + _NUMBER + r"[%％]", "批发渗透率（%）"
    )
    # 狭义插混与增程分列。不能将已包含增程的广义插混再次相加。
    bev = _one(text, period + r"纯电动批发销量" + _CARS, "纯电批发量（万辆）")
    phev = _one(text, period + r"狭义插混(?:批发)?销量" + _CARS, "狭义插混销量（万辆）")
    erev = _one(text, period + r"增程式批发(?:销量)?" + _CARS, "增程批发量（万辆）")
    if auto <= 0 or nev > auto or share > 100 or abs(share - 100 * nev / auto) > 0.21:
        raise ValueError("乘用车批发量与渗透率不一致")
    if abs(bev + phev + erev - nev) > 0.21:
        raise ValueError("乘用车分动力批发量与总量不一致")
    return (
        dict(auto=auto, nev=nev, production=production, share=share),
        dict(bev=bev, phev=phev, erev=erev, passenger=nev),
    )


def validate_source(domain: str, month: str, url: str) -> None:
    if domain not in _ARTICLES or not re.fullmatch(r"20[0-9]{2}-(?:0[1-9]|1[0-2])", month):
        raise ValueError("统计口径或月份格式不支持")
    if len(url) > 300 or not any(re.fullmatch(route, url) for route in _ARTICLES[domain]):
        raise ValueError("只支持该口径白名单内的 HTTPS 月报文章链接")


def collect_month(domain: str, month: str, url: str) -> list[dict]:
    """同步调用。返回一个月的已核验指标，乘联会月报同时返回批发与动力结构。"""
    validate_source(domain, month, url)
    raw = asyncio.run(_fetch(url))
    try:
        doc = html.fromstring(raw.decode("utf-8-sig"), parser=html.HTMLParser(no_network=True))
    except (UnicodeError, etree.ParserError) as exc:
        raise ValueError("无法读取 UTF-8 月报正文") from exc
    for node in doc.xpath("//script|//style|//nav|//footer|//noscript"):
        node.drop_tree()
    published = _published(doc)
    title = re.sub(r"\s+", "", doc.xpath("string(//title)"))
    containers = doc.xpath(
        '//*[@id="content" or @id="con_con" or contains(concat(" ",normalize-space(@class)," ")," jieshao ")]'
    )
    text = re.sub(
        r"\s+", "", "".join(n.text_content() for n in containers or doc.xpath("//body") or [doc])
    )
    if any(flag in text for flag in ("请完成安全验证", "访问受限", "请输入验证码", "请登录后查看")):
        raise ValueError("网页访问受限，已停止")
    year, number = map(int, month.split("-"))
    if published and published[:7] < month:
        raise ValueError("来源发布日期早于目标月份")
    full = rf"{year}年0?{number}月份?"
    expected = {
        "battery": "动力电池",
        "structure": "全国乘用车市场分析",
        "industry": "汽车工业经济运行情况",
    }
    if url.startswith("https://www.yicai.com/"):
        # 快讯标题仅给月份。只有发布日期在次月时，才能唯一确定其所指年份。
        next_month = f"{year + (number == 12):04d}-{number % 12 + 1:02d}"
        if (
            not published
            or published[:7] != next_month
            or not re.match(rf"0?{number}月国内动力电池装车量", title)
        ):
            raise ValueError("快讯标题或发布日期无法确认目标月份")
    elif not re.search(full + expected[domain], title):
        raise ValueError("月报标题与目标月份或口径不符")
    # 禁止从 1-9 月、1 至 9 月、上年同月等表达式中截取末尾月份。
    period = rf"(?<![0-9年\-–—－~～至到])(?<!累计)(?:{year}年)?0?{number}月份?[，,]?"
    if domain == "structure":
        wholesale, structure = _passenger(text, period)
        results = [("wholesale", wholesale), ("structure", structure)]
    else:
        parse = _battery if domain == "battery" else _industry
        results = [(domain, parse(text, period))]
    digest = hashlib.sha256(raw).hexdigest()
    return [
        dict(
            domain=kind,
            month=month,
            urls=[url],
            values=values,
            published=published,
            vehicle=None,
            source_sha256=digest,
            source_title=title[:200],
        )
        for kind, values in results
    ]
