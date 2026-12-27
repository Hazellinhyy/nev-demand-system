"""投递真实十月月包，等待后台时钟和已打开的首页自动更新，不触发手动更新。"""

import argparse
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from browser_vue import ROOT, server
from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default="chromium")
    parser.add_argument(
        "--feed", action="store_true", help="使用自动计划和外部只读目录复验断网到件"
    )
    args = parser.parse_args()
    prepared: list[tuple[Path, Path, Path]] = []

    def prepare(root: Path, env: dict[str, str]):
        # 此时服务尚未启动，只变更本次新建的临时库。保留十月核验凭据。
        db = root / "system.db"
        package = root / "2026-10.nev-sales.json"
        if args.feed:
            destination = root / "可信外部目录" / package.name
            env["NEV_SALES_FEED_DIR"] = str(destination.parent)
        else:
            destination = root / "updates" / "sales-inbox" / package.name
        subprocess.run(
            [
                sys.executable,
                "-c",
                "from backend.services.update_worker import init_update_db; init_update_db()",
            ],
            cwd=ROOT,
            env=env,
            check=True,
        )
        with closing(sqlite3.connect(db)) as c, c:
            assert (
                c.execute(
                    "UPDATE ev_snapshots SET state='对照样本' WHERE month='2026-10' AND state='已入库'"
                ).rowcount
                == 1
            )
            c.execute(
                "UPDATE ev_config SET enabled=1, update_mode=?, next_run=?",
                ("auto" if args.feed else "offline", time.time() + 86400),
            )
        subprocess.run(
            [
                sys.executable,
                "-m",
                "scripts.capture.sales_month",
                "2026-10",
                "--pack",
                "evidence/live/2026-10.json",
                "--output",
                str(package),
            ],
            cwd=ROOT,
            env=env,
            check=True,
            capture_output=True,
        )
        prepared.append((db, package, destination))

    with server("offline_admin", prepare=prepare) as (url, _), sync_playwright() as playwright:
        assert len(prepared) == 1
        db, package, destination = prepared[0]
        browser = playwright.chromium.launch(channel=args.channel, headless=True)
        try:
            tab = browser.new_page(viewport={"width": 1024, "height": 768})
            errors = []
            tab.on("pageerror", lambda e: errors.append(str(e)))
            tab.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
            tab.on(
                "response",
                lambda r: (
                    errors.append((r.status, r.url))
                    if r.status >= 400 or not r.url.startswith(url + "/")
                    else None
                ),
            )
            with tab.expect_response(
                lambda r: urlsplit(r.url).path == "/api/market/overview"
            ) as september:
                tab.goto(url + "/web/")
            initial = september.value.json()
            assert initial["kpis"]["latest_month"] == "2026-09"
            expect(tab.locator("#kpiTotal")).to_have_text(f"{initial['kpis']['total_sales']:,}")
            started = time.monotonic()
            with tab.expect_response(
                lambda r: urlsplit(r.url).path == "/api/market/overview", timeout=150000
            ) as october:
                destination.parent.mkdir(parents=True, exist_ok=True)
                package.replace(destination)
            latest = october.value.json()
            assert latest["kpis"]["latest_month"] == "2026-10"
            assert latest["meta"]["version_digest"] != initial["meta"]["version_digest"]
            assert (
                latest["kpis"]["total_sales"] - initial["kpis"]["total_sales"]
                == latest["kpis"]["latest_sales"]
            )
            expect(tab.locator("#kpiLatest")).to_have_text(f"{latest['kpis']['latest_sales']:,}")
            expect(tab.locator("#kpiTotal")).to_have_text(f"{latest['kpis']['total_sales']:,}")
            with closing(sqlite3.connect(db)) as c:
                assert c.execute(
                    "SELECT kind, trigger_source, state FROM ev_runs ORDER BY id DESC LIMIT 1"
                ).fetchone() == ("offline", "scheduled", "已入库")
                assert c.execute(
                    "SELECT COUNT(*) FROM ev_snapshots WHERE month='2026-10' AND state='已入库'"
                ).fetchone() == (1,)
                if args.feed:
                    assert destination.read_bytes()
                    assert (
                        "外部目录"
                        in c.execute(
                            "SELECT origin FROM ev_snapshots WHERE month='2026-10' AND state='已入库'"
                        ).fetchone()[0]
                    )
                    assert not list(
                        (db.parent / "updates" / "sales-inbox").glob("*.nev-sales.json")
                    )
                    assert c.execute("SELECT next_run FROM ev_config").fetchone()[0] > time.time()
            assert not errors, errors
            print(
                f"PASS 无人工更新或页面重载，投包至首页刷新 {time.monotonic() - started:.1f}s，九月到十月。"
                + ("自动计划 · 外部目录" if args.feed else "离线计划 · 本机目录")
            )
        finally:
            browser.close()


if __name__ == "__main__":
    main()
