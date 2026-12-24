"""交付目录应当可以脱离在线服务阅读，三个 CSV 摘要应与离线入口一致。"""

import codecs
import csv
import hashlib
import json
from html.parser import HTMLParser
from pathlib import Path

import pytest

from backend.core.files import file_sha256

BASE = Path(__file__).resolve().parents[1]


class LocalLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = set()

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.paths.add(dict(attrs)["href"])


# 固定发布快照，独立于同目录可重新生成的校验摘要。未来新增月份不套用本表。
SALES = "车型月销量_2015-01至2026-10.csv"
SAMPLE = "新能源预测样本_七列.csv"
SPECS = "汽车之家_全部已入库配置.csv"
RELEASE = {
    SALES: (
        71717,
        7,
        "utf-8-sig",
        "81c651459b0db623d5262742893ba2b7403b6a8d0cb3bfcb6ac94e83f9d0b547",
    ),
    SAMPLE: (
        17014,
        7,
        "utf-8-sig",
        "7b6c042ba3f65642f6948740a89a9223a7df3b38d4222dea4b3dbf832f32daa2",
    ),
    SPECS: (
        23064,
        1689,
        "gb18030",
        "3a13f6c3dec8e62fa0f8627e2a086cd812d0615269b648cc62d7aa4b4adb1a91",
    ),
}
COLUMNS = ["年月", "排名", "车型", "销量", "厂商", "售价（万元）", "车型ID"]


def verify_csv(folder, filename, meta):
    rows, width, encoding, digest = RELEASE[filename]
    path = folder / filename
    with path.open("rb") as source:
        assert (source.read(3) == codecs.BOM_UTF8) == (encoding == "utf-8-sig")
    count = 0
    with path.open(encoding=encoding, newline="") as source:
        reader = csv.reader(source, strict=True)
        header = next(reader)
        assert len(header) == width
        if filename == SPECS:
            assert header[:6] == [
                "车型",
                "厂商指导价(元)",
                "经销商报价",
                "厂商",
                "级别",
                "能源类型",
            ]
            assert hashlib.sha256(json.dumps(header, ensure_ascii=False).encode()).hexdigest() == (
                "10256811ddc48c9bb21bc70296ee2439103daf9b18d19514e310c000226dfbb1"
            )
        else:
            assert header == COLUMNS
        names = set()
        missing_makers = []
        last = ("", 0)
        for count, row in enumerate(reader, 1):
            assert len(row) == width, f"{filename} 第 {count} 行列宽错误"
            if filename == SPECS:
                assert row[0].strip() and row[0] not in names
                names.add(row[0])
                if not row[3].strip():
                    missing_makers.append(row[0])
            else:
                month, rank = row[0], int(row[1])
                assert "2015-01" <= month <= "2026-10" and (month, rank) > last
                assert row[2].strip() and row[4].strip() and int(row[3]) > 0
                if filename == SALES:
                    assert rank == (last[1] + 1 if month == last[0] else 1)
                last = month, rank
    if filename == SPECS:
        # 保留发布时空缺的厂商字段，不能根据车名自行补齐。
        assert missing_makers == ["猛士M HUNTER 2024款 天使合伙人"]
    assert count == rows, f"{filename} 行数错误"
    assert file_sha256(path) == digest
    assert meta == {"rows": rows, "columns": width, "encoding": encoding, "sha256": digest}


def check_links(base):
    links = LocalLinks()
    links.feed((base / "打开即看.html").read_text(encoding="utf-8"))
    for link in links.paths:
        assert (base / link).is_file(), link
    return links.paths


def test_offline_downloads_and_integrity():
    links = check_links(BASE)
    result_dir = BASE / "结果数据"
    summary = json.loads((result_dir / "校验摘要.json").read_text(encoding="utf-8"))
    assert set(summary) == set(RELEASE)
    for filename, meta in summary.items():
        assert "结果数据/" + filename in links
        verify_csv(result_dir, filename, meta)


@pytest.mark.parametrize("defect", ["列宽", "行数"])
def test_corrupt_delivery_with_regenerated_summary(tmp_path, defect):
    with (BASE / "结果数据" / SALES).open("rb") as source:
        content = source.readline() + source.readline().rstrip()
    path = tmp_path / SALES
    path.write_bytes(content + (b",unexpected" if defect == "列宽" else b""))
    info = tmp_path / "校验摘要.json"
    info.write_text(
        json.dumps({SALES: dict(rows=1, columns=7, encoding="utf-8-sig", sha256=file_sha256(path))})
    )
    with pytest.raises(AssertionError, match=defect):
        verify_csv(tmp_path, SALES, json.loads(info.read_text())[SALES])


def test_missing_linked_report(tmp_path):
    page = tmp_path / "打开即看.html"
    page.write_text('<a href="reports/缺失.html">报告</a>', encoding="utf-8")
    with pytest.raises(AssertionError, match="缺失"):
        check_links(tmp_path)


def test_history_archive_is_materialized():
    path = BASE / "evidence/full/历史存档_教师列.csv"
    assert path.stat().st_size == 106287480, "请先运行 git lfs pull"
    checksum = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            checksum.update(chunk)
    assert (
        checksum.hexdigest() == "186617ecf6843aec10b04de1d07f118e66a75f41c0b2cdc3190c0739e644bd9c"
    )
