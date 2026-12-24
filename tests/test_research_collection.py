"""行业月报采集测试。仅使用人工构造的短页面，无联网请求。"""

import asyncio
import hashlib

import pytest

from backend.services import research_collection as collector

BATTERY = "https://www.ne-time.cn/web/article/40018"
BRIEF = "https://www.yicai.com/brief/103322643.html"
CADA = "https://cada.cn/Trends/info_91_10597.html"
MIIT = (
    "https://www.miit.gov.cn/gxsj/tjfx/zbgy/qc/art/2026/art_3eee5c5b7d384a5a9e3c58cfb89f26f9.html"
)

CAR_TEXT = """
  <div class="jieshao">
   1-10月全国乘用车厂商批发2600万辆。10月全国乘用车厂商批发200万辆。
   10月新能源乘用车生产达到125万辆。10月新能源乘用车批发销量达到120万辆。
   10月新能源车厂商批发渗透率60%。10月纯电动批发销量70万辆。
   10月狭义插混销量40万辆。10月增程式批发10万辆。
  </div>
"""
POWER = """
  9月，国内动力电池装车量61.8GWh，其中三元电池装车量11GWh，
  磷酸铁锂电池装车量50GWh。1-9月，国内动力电池累计装车量628GWh。
"""
INDUSTRY = """
  2025年3月，汽车产销分别完成156万辆和165万辆。
  1-3月，汽车产销分别完成570万辆和590万辆。
  3月，汽车产销分别完成150万辆和160万辆。
  3月，新能源汽车产销分别完成90万辆和80万辆。
  数据来源为中国汽车工业协会。
"""


@pytest.fixture
def page(monkeypatch):
    def configure(title, body, meta=""):
        raw = f"<html><head><title>{title}</title>{meta}</head><body>{body}</body></html>".encode()

        async def fetch(url):
            return raw

        monkeypatch.setattr(collector, "_fetch", fetch)
        return hashlib.sha256(raw).hexdigest()

    return configure


def test_battery_month_uses_publication_not_cumulative(page):
    digest = page(
        "电池联盟丨2026年9月动力电池月度信息",
        POWER,
        '<meta property="article:published_time" content="2026-10-14T17:00:00Z">',
    )
    (item,) = collector.collect_month("battery", "2026-09", BATTERY)
    assert item["published"] == "2026-10-15"
    assert item["values"] == {"total": 61.8, "lfp": 50, "ncm": 11}
    assert item["urls"] == [BATTERY] and item["source_sha256"] == digest


def test_battery_repeated_headline_and_missing_year(page):
    page("9月国内动力电池装车量61.8GWh", "<h1>2026/10/31</h1>9月国内动力电池装车量61.8GWh" + POWER)
    (item,) = collector.collect_month("battery", "2026-09", BRIEF)
    assert item["published"] == "2026-10-31"
    with pytest.raises(ValueError, match="月份"):
        collector.collect_month("battery", "2024-09", BRIEF)


def test_industry_month_and_units(page):
    page(
        "2026年3月汽车工业经济运行情况",
        INDUSTRY,
        '<meta name="PubDate" content="2026-04-15 16:35">',
    )
    (item,) = collector.collect_month("industry", "2026-03", MIIT)
    assert item["values"] == {"production": 90, "nev": 80, "auto": 160}
    assert item["published"] == "2026-04-15"


def test_wholesale_and_structure_one_source(page):
    page("2026年10月份全国乘用车市场分析", "时间:2026-11-17 " + CAR_TEXT)
    wholesale, structure = collector.collect_month("structure", "2026-10", CADA)
    assert wholesale["domain"] == "wholesale" and structure["domain"] == "structure"
    assert wholesale["values"] == {"production": 125, "nev": 120, "auto": 200, "share": 60}
    assert structure["values"] == {"bev": 70, "phev": 40, "erev": 10, "passenger": 120}
    assert wholesale["source_sha256"] == structure["source_sha256"]
    assert wholesale["published"] == "2026-11-17"


@pytest.mark.parametrize(
    "url",
    [
        BATTERY.replace("https:", "http:"),
        BATTERY + "?id=55",
        CADA,
        BATTERY + "/",
        "https://www.ne-time.cn.example.com/web/article/40018",
        "https://www.ne-time.cn@127.0.0.1/web/article/40018",
        "https://www.ne-time.cn:443/web/article/40018",
        "https://www.ne-time.cn/web/article/../40018",
    ],
)
def test_reject_offsite_before_request(monkeypatch, url):
    async def unexpected(_):
        pytest.fail("未通过来源校验的地址不允许发起请求")

    monkeypatch.setattr(collector, "_fetch", unexpected)
    with pytest.raises(ValueError, match="白名单"):
        collector.collect_month("battery", "2026-09", url)


@pytest.mark.parametrize(
    "replace",
    [
        ("9月，", "1至9月，"),
        ("9月，", "2025年9月，"),
        ("61.8GWh", "61.8MWh"),
        ("50GWh", "60GWh"),
        ("动力电池装车量", "动力电池销量"),
        ("磷酸铁锂电池", "1–9月，磷酸铁锂电池"),
    ],
)
def test_reject_ambiguous_battery(page, replace):
    page("2026年9月动力电池月度信息", POWER.replace(*replace))
    with pytest.raises(ValueError):
        collector.collect_month("battery", "2026-09", BATTERY)


@pytest.mark.parametrize(
    "replace",
    [
        ("狭义插混", "插混"),
        ("批发销量达到120", "零售销量达到120"),
        ("70万辆", "55万辆"),
        ("10月新能源乘用车生产", "1-10月新能源乘用车生产"),
        ("10月增程式", "1—10月增程式"),
        ("60%", "51%"),
    ],
)
def test_reject_retail_broad_plugin_and_wrong_sums(page, replace):
    page("2026年10月全国乘用车市场分析", CAR_TEXT.replace(*replace))
    with pytest.raises(ValueError):
        collector.collect_month("structure", "2026-10", CADA)


def test_reject_wrong_article_and_annual_industry(page):
    page("2026年2月汽车工业经济运行情况", INDUSTRY)
    with pytest.raises(ValueError, match="标题"):
        collector.collect_month("industry", "2026-03", MIIT)
    page("2026年3月汽车工业经济运行情况", INDUSTRY.replace("3月，汽车", "1-3月，汽车"))
    with pytest.raises(ValueError):
        collector.collect_month("industry", "2026-03", MIIT)


@pytest.mark.parametrize("failure", [301, 403, 429, "large", "timeout", "json"])
def test_transport_stops_without_retry_or_redirect(monkeypatch, failure):
    calls = []

    class Response:
        content_type = "application/json" if failure == "json" else "text/html"
        headers = {}
        status = failure if isinstance(failure, int) else 200
        content_length = None

        @property
        def content(self):
            return self

        async def iter_chunked(self, size):
            yield bytes(collector._LIMIT + 1)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Session(Response):
        def __init__(self, **kwargs):
            assert kwargs["timeout"].total <= 15
            assert not kwargs["auto_decompress"]

        def get(self, url, **kwargs):
            assert not kwargs["allow_redirects"] and kwargs["ssl"].check_hostname
            calls.append(url)
            if failure == "timeout":
                raise asyncio.TimeoutError()
            return Response()

    monkeypatch.setattr(collector.aiohttp, "ClientSession", Session)
    with pytest.raises(ValueError):
        collector.collect_month("battery", "2026-09", BATTERY)
    assert calls == [BATTERY]
