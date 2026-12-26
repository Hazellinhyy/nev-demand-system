"""从系统原生脚本启动一次临时服务，核对交付的 Vue、SQLite、版本切换与备份演练。"""

from __future__ import annotations

import argparse
import os
import platform
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from browser_vue import ROOT, account, kpis, response
from playwright.sync_api import expect, sync_playwright


def launcher() -> list[str]:
    if os.name == "nt":
        return [os.environ["COMSPEC"], "/d", "/c", "call", str(ROOT / "run_windows.bat")]
    return [str(ROOT / ("run_mac.command" if sys.platform == "darwin" else "run_mac_linux.sh"))]


def exercise(url: str, channel: str) -> str:
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=channel, headless=True)
        try:
            tab = browser.new_page(viewport={"width": 1440, "height": 900})
            tab.set_default_timeout(60000)
            tab.on("pageerror", lambda error: errors.append(str(error)))
            tab.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
            tab.on(
                "response",
                lambda res: (
                    errors.append((res.status, res.url))
                    if res.status >= 400 or not res.url.startswith(url + "/")
                    else None
                ),
            )
            path = "/api/market/overview"
            current = response(tab, path, lambda: tab.goto(url + "/"), auth=False).json()
            kpis(tab, current["kpis"])
            assert current["kpis"]["latest_month"] == "2026-10"
            previous = response(
                tab,
                path,
                lambda: tab.locator("#dataVersion").select_option("baseline"),
                version="baseline",
                auth=False,
            ).json()
            kpis(tab, previous["kpis"])
            assert previous["kpis"]["latest_month"] == "2026-05"
            assert previous["meta"]["version_digest"] != current["meta"]["version_digest"]
            first = tab.locator("#topVehicles tr").first
            profile = response(
                tab,
                "/api/market/vehicle",
                first.locator("a").first.click,
                version="baseline",
                auth=False,
            ).json()
            expect(tab.locator("#vehicleProfile")).to_contain_text(profile["vehicle"])
            expect(tab.locator("#vehicleTrend .plot")).to_be_visible()
            tab.goto(url + "/web/")
            tab.locator("#kpiTotal").wait_for()
            account(tab, "desktop_viewer", secrets.token_urlsafe(20))
            assert not errors, errors
            return browser.version
        finally:
            browser.close()


def run(directory: Path, channel: str) -> None:
    # 使用本项目已配置好的解释器，禁止烟测自动安装依赖或连接个人运行环境。
    python = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        raise RuntimeError("请先在项目根目录运行 python start.py install")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("NEV_") and k not in {"SALES_FILE", "SPECS_FILE"}
    }
    db = directory / "答辩 资料 #1" / "系统.db"
    env.update(NEV_DB_FILE=str(db), PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    program = launcher()

    def command(action, *extra):
        return [*program, action, *extra, "--profile", "demo", "--port", str(port)]

    def invoke(action, *extra):
        subprocess.run(command(action, *extra), cwd=directory, env=env, check=True, timeout=90)

    invoke("check")
    assert not db.exists()
    opener = build_opener(ProxyHandler({}))
    server = subprocess.Popen(command("start", "--no-browser"), cwd=directory, env=env)
    try:
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if server.poll() is not None:
                raise RuntimeError("桌面启动器已提前退出")
            try:
                with opener.open(url + "/api/health", timeout=3) as check:
                    if check.status == 200 and db.is_file():
                        break
            except (URLError, TimeoutError):
                pass
            time.sleep(0.25)
        else:
            raise TimeoutError("桌面启动器未能在 180 秒内就绪")
        invoke("health")
        browser = exercise(url, channel)
    finally:
        if server.poll() is None:
            try:
                invoke("stop")
                server.wait(40)
            finally:
                if server.poll() is None:
                    server.terminate()
                    server.wait(15)
    assert server.returncode == 0
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert conn.execute("SELECT username,role FROM users").fetchall() == [
            ("desktop_viewer", "viewer")
        ]
    invoke("backup")
    (bundle,) = (db.parent / "backups").glob("*/manifest.json")
    invoke("verify", str(bundle.parent))
    invoke("drill", str(bundle.parent))
    result = (
        f"PASS {platform.system()} {platform.machine()} · {Path(program[-1]).name} · "
        f"Python {platform.python_version()} · SQLite {sqlite3.sqlite_version} · Chromium {browser} · "
        "中文路径、启动、健康检查、版本切换、车型详情、注册、停服、备份与恢复演练"
    )
    print(result, flush=True)
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as out:
            out.write(result + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default="chromium")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="nev-desktop-") as temp:
        run(Path(temp), args.channel)
