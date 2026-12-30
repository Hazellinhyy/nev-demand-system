"""国家能源局月末充电枪存量。只跟随官网公开月报，按原始发布日期记录。"""

# cspell:words xwfb publishdate
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin

from lxml import html

from ..collection.oweidata import CST, now
from ..core import config
from ..schemas.freshness import ARTICLE, ChargingMonth
from .research_collection import _fetch

_INDEX = "https://www.nea.gov.cn/"
_TITLE = re.compile(r"电动汽车充电(?:基础)?设施(?:数据|总数|快速发展)")
_PERIOD = re.compile(r"(20[0-9]{2})年(0?[1-9]|1[0-2])月")
_COUNT = r"(?:达到|达|为)?([0-9]{1,6}(?:\.[0-9])?)万个"
_SEED = config.ROOT / "data" / "industry" / "charging.json"
_HISTORY = _SEED.with_name("charging_history.json")
_LOCK = threading.Lock()


def _doc(raw: bytes):
    try:
        doc = html.fromstring(raw.decode("utf-8-sig"), parser=html.HTMLParser(no_network=True))
    except (UnicodeError, html.etree.ParserError) as exc:
        raise ValueError("无法解析国家能源局公开网页") from exc
    for node in doc.xpath("//script|//style|//noscript"):
        node.drop_tree()
    return doc


def _month(text: str) -> str:
    match = _PERIOD.search(text)
    if not match:
        raise ValueError("月报缺少具体统计月份")
    return f"{match[1]}-{int(match[2]):02d}"


def discover(raw: bytes) -> list[str]:
    doc = _doc(raw)
    urls = set()
    for a in doc.xpath("//a[@href]"):
        title = re.sub(r"\s+", "", a.text_content())
        if _TITLE.search(title):
            url = urljoin(_INDEX, a.get("href"))
            if ARTICLE.fullmatch(url):
                urls.add(url)
    if not urls and len(doc.xpath('//a[contains(@href,"/xwfb/")]')) == 0:
        raise ValueError("未能识别国家能源局公开新闻栏目")
    return sorted(urls, reverse=True)[:4]


def parse_article(url: str, raw: bytes) -> ChargingMonth:
    doc = _doc(raw)
    title = re.sub(r"\s+", "", doc.xpath("string(//title)"))
    published = doc.xpath('//meta[@name="publishdate"]/@content')
    if not _TITLE.search(title) or len(published) != 1:
        raise ValueError("来源标题或发布日期缺失")
    body = re.sub(r"\s+", "", "".join(doc.xpath("//p//text()")))
    body = body.replace("(", "（").replace(")", "）")
    periods = re.findall(r"截至(20[0-9]{2}年[0-9]{1,2}月底)", body)
    if len(set(periods)) != 1:
        raise ValueError("未能唯一确定统计月份")
    month = _month(periods[0])
    if _PERIOD.search(title) and _month(title) != month:
        raise ValueError("标题与正文月份不同")

    def number(label: str) -> float:
        hits = set(re.findall(label + _COUNT, body))
        if len(hits) != 1:
            raise ValueError("月报数量缺失、单位不符或有歧义")
        return float(hits.pop())

    return ChargingMonth(
        month=month,
        published=published[0],
        url=url,
        total=number(r"电动汽车充电基础设施（枪）总数"),
        public=number(r"公共充电设施（枪）"),
        private=number(r"私人充电设施（枪）"),
    )


def _rows(values: list) -> dict[str, ChargingMonth]:
    if not isinstance(values, list):
        raise ValueError("充电设施月份列表格式不符")
    rows = [ChargingMonth.model_validate(item) for item in values]
    result = {row.month: row for row in rows}
    if len(rows) != len(result):
        raise ValueError("充电设施统计月份重复")
    return result


def _cache() -> Path:
    cache = config.desktop_dir()
    if cache.is_symlink() or (cache / "charging.json").is_symlink():
        raise ValueError("充电月报缓存仅支持普通文件")
    return cache / "charging.json"


def _seed_rows() -> dict[str, ChargingMonth]:
    rows = _rows(json.loads(_SEED.read_text(encoding="utf-8")))
    history = _rows(json.loads(_HISTORY.read_text(encoding="utf-8")))
    if any(row != rows[key] for key, row in history.items() if key in rows):
        raise ValueError("充电设施历史与随附月报冲突")
    return history | rows


def _read() -> tuple[dict[str, ChargingMonth], str | None, str]:
    rows = _seed_rows()
    if not config.is_desktop() or not _cache().exists():
        return rows, None, "idle"
    record = json.loads(_cache().read_text(encoding="utf-8"))
    if not isinstance(record, dict) or record.get("status") not in (
        "updated",
        "current",
        "error",
        "pending",
    ):
        raise ValueError("充电设施更新状态不符")
    stamp = record.get("checked_at")
    if not isinstance(stamp, str) or not datetime.fromisoformat(stamp).tzinfo:
        raise ValueError("充电设施检查时间不符")
    extra = _rows(record.get("items", []))
    if any(row != rows[k] for k, row in extra.items() if k in rows):
        raise ValueError("本地记录与随附月报冲突")
    return rows | extra, stamp, record["status"]


def _payload(rows: dict[str, ChargingMonth], checked_at: str | None, status: str) -> dict:
    return dict(
        items=[rows[k].model_dump() for k in sorted(rows)], checked_at=checked_at, status=status
    )


def charging_summary() -> dict:
    try:
        rows, stamp, status = _read()
    except (OSError, ValueError):
        try:
            rows = _seed_rows()
        except (OSError, ValueError):
            rows = {}
        return _payload(rows, None, "error")
    return _payload(rows, stamp, "checking" if _LOCK.locked() else status)


def _save(payload: dict) -> None:
    path = _cache()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


async def _check(rows: dict[str, ChargingMonth]) -> tuple[dict[str, ChargingMonth], str]:
    urls = discover(await _fetch(_INDEX))
    result = dict(rows)
    for url in urls:
        row = parse_article(url, await _fetch(url))
        previous = result.get(row.month)
        if previous and previous != row:
            raise ValueError("同月出现不同原文或数据，保留原记录待人工复查")
        result[row.month] = row
    if result != rows:
        return result, "updated"
    last = (datetime.now(CST).date().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    return result, "current" if last in rows else "pending"


def refresh_charging() -> None:
    """只由桌面调度器的联网计划触发。读取页面和切换筛选条件不会联网。"""
    if not config.is_desktop() or not _LOCK.acquire(blocking=False):
        return
    try:
        rows, _, _ = _read()
        try:
            rows, status = asyncio.run(_check(rows))
        except (OSError, ValueError, asyncio.TimeoutError):
            logging.exception("充电月报检查失败，沿用已核验数据")
            status = "error"
        _save(_payload(rows, now(), status))
    finally:
        _LOCK.release()
