"""交付目录应当可以脱离在线服务阅读，三个 CSV 摘要应与离线入口一致。"""

import hashlib
import json
from html.parser import HTMLParser
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]


class LocalLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = set()

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.paths.add(dict(attrs)["href"])


def test_offline_downloads_and_integrity():
    links = LocalLinks()
    links.feed((BASE / "打开即看.html").read_text(encoding="utf-8"))
    for link in links.paths:
        assert (BASE / link).is_file(), link
    result_dir = BASE / "结果数据"
    summary = json.loads((result_dir / "校验摘要.json").read_text(encoding="utf-8"))
    assert {(s["rows"], s["columns"]) for s in summary.values()} == {
        (71717, 7),
        (17014, 7),
        (23064, 1689),
    }
    for filename, meta in summary.items():
        assert "结果数据/" + filename in links.paths
        checksum = hashlib.sha256()
        with (result_dir / filename).open("rb") as fp:
            for buf in iter(lambda: fp.read(2**20), b""):
                checksum.update(buf)
        assert checksum.hexdigest() == meta["sha256"]


def test_history_archive_is_materialized():
    path = BASE / "evidence/full/历史存档_教师列.csv"
    assert path.stat().st_size == 106287480, "请先运行 git lfs pull"
    checksum = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            checksum.update(chunk)
    assert checksum.hexdigest() == "186617ecf6843aec10b04de1d07f118e66a75f41c0b2cdc3190c0739e644bd9c"
