"""离线脚本的输出与报告链接。默认产物置于 data/rechecks。"""

import os
from argparse import ArgumentParser
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
RECHECKS = ROOT / "data/rechecks"


def add_report_dir(parser: ArgumentParser) -> None:
    parser.add_argument(
        "--report-dir",
        type=Path,
        help="仅指定 HTML 输出目录。默认为复核目录，显式指定 reports 可重建交付页。",
    )


def report_path(directory: Path, name: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    return directory / name


def directory_url(page: Path, directory: Path) -> str:
    """从 HTML 文件到目录的相对 URL，跨 Windows 盘符时使用本地文件 URL。"""
    try:
        path = Path(os.path.relpath(directory.resolve(), page.parent.resolve()))
    except ValueError:
        return directory.resolve().as_uri().rstrip("/") + "/"
    if path == Path("."):
        return ""
    # 中文目录名保持可读，避免空格和 URL 保留符破坏链接。
    return "".join(c if c.isalnum() else quote(c) for c in path.as_posix()) + "/"
