"""离线复核入口、专题页及外部存档输入边界。"""

import io
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from lxml import html

from backend.collection.vault_reader import _csv_members
from scripts.build.make_report import build
from scripts.paths import ROOT, directory_url


def local_files(page):
    doc = html.fromstring(page.read_text(encoding="utf-8"))
    for href in doc.xpath("//a/@href | //img/@src"):
        url = urlsplit(href)
        if url.scheme in {"https", "http", "data"}:
            continue
        if url.scheme == "file":
            path = Path(url2pathname(url.path))
        else:
            assert not url.scheme and not url.netloc, href
            path = page.parent / unquote(url.path)
        assert path.is_file(), (page, href)
        yield path.resolve()


def test_all_topic_pages_are_reachable():
    reports = set((ROOT / "reports").glob("*.html"))
    linked = set(local_files(ROOT / "打开即看.html"))
    assert len(reports) == 5
    assert reports <= linked
    assets = {asset for page in reports for asset in local_files(page)}
    shots = ROOT / "evidence/screenshots"
    assert {shots / name for name in ("oct.webp", "may.webp", "source.webp")} <= assets


def test_rebuilt_report_uses_bundled_links(tmp_path):
    build(tmp_path)
    page = tmp_path / "01_实测报告.html"
    assets = set(local_files(page))
    assert ROOT / "reports/00_全目录与历史年款核验.html" in assets
    assert ROOT / "evidence/benchmark.json" in assets
    for filename in ("live/2026-05.csv", "increment.csv", "summary.json"):
        assert (tmp_path / filename).read_bytes() == (ROOT / "evidence" / filename).read_bytes()


def test_snapshot_links_preserve_unicode_and_escape_reserved_characters(tmp_path):
    page = tmp_path / "打开即看.html"
    assert directory_url(page, tmp_path) == ""
    assert directory_url(page, tmp_path / "结果数据") == "结果数据/"
    assert directory_url(page, tmp_path / "查询 #1") == "查询%20%231/"


def test_external_builders_reject_unrelated_inputs(tmp_path):
    archive = tmp_path / "unrelated.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.comment = b"unrelated"
    for module, inputs, reason in [
        ("build_archive", [archive], "请使用指定版本"),
        ("extract_archives", [archive, archive], "Git 文件版本不同"),
    ]:
        output = tmp_path / module
        result = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-m",
                "scripts.build." + module,
                *inputs,
                "--output",
                output,
            ],
            cwd=ROOT,
            capture_output=True,
            encoding="utf-8",
        )
        assert result.returncode != 0
        assert reason in result.stderr
        assert not output.exists()


def test_vault_reader_keeps_only_complete_regular_csv_members():
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as bundle:
        link = tarfile.TarInfo("shortcut.csv")
        link.type = tarfile.SYMTYPE
        link.linkname = "first.csv"
        bundle.addfile(link)
        for name in ("./first.csv", "meta.json", "last.csv"):
            data = name.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            bundle.addfile(info, io.BytesIO(data))
        end = bundle.offset
    raw = archive.getvalue()
    assert list(_csv_members(raw)) == [("first.csv", b"./first.csv"), ("last.csv", b"last.csv")]
    # 最后一个条目仅剩文件头与两个字节，前面完整的 CSV 仍可核验。
    assert list(_csv_members(raw[: end - 510])) == [("first.csv", b"./first.csv")]
