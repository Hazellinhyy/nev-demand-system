"""Teacher workbooks, frozen experiments and exports with a disposable local server."""

import argparse
import secrets
from pathlib import Path
from zipfile import ZipFile

from browser_vue import account, server, visit
from playwright.sync_api import expect, sync_playwright


def run(tab, url, shots):
    tab.goto(url + "/")
    account(tab, "lab_admin", secrets.token_urlsafe(18))
    visit(tab, "research", "form.panel")

    def btn(name):
        return tab.get_by_role("button", name=name, exact=True)

    with tab.expect_response("**/api/research/sync") as response:
        btn("归档随包补证").click()
    rid = response.value.json()["release_id"]
    assert rid
    tab.locator("form.panel").wait_for()
    book = tab.get_by_label("研究档案")
    for i in range(4):
        book.select_option(index=i)
        with tab.expect_response("**/api/research/rolling") as response:
            btn("运行预览").click()
        data = response.value.json()
        assert data["id"] is None and len(data["details"]) == 114
        assert sum(c["status"] == "一致" for c in data["checks"]) == 33
        expect(tab.get_by_text("各起点预测明细（114 点）", exact=True)).to_be_visible()
        assert all(item["count"] == 2 for item in data["later"])
        print(
            data["vehicle"],
            "33 matched + 2 later; rolling 114 / WAPE",
            round(data["metrics"]["wape"], 5),
        )
    expect(tab.locator("main .plot svg").first).to_be_visible()
    if shots:
        tab.screenshot(path=shots / "rolling.png")
    for kind in ("rolling", "battery"):
        if kind == "battery":
            tab.goto(url + "/web/#/research")
            btn("电池需求").click()
            tab.get_by_label("信息日（选填）").fill("2026-12-14")
            expect(tab.get_by_label("训练截止")).to_have_value("2026-10")
            tab.get_by_label("训练截止").select_option("2026-05")
            tab.get_by_label("乘用车销量变化").fill("10")
            with tab.expect_response("**/api/research/battery") as response:
                btn("运行预览").click()
            data = response.value.json()
            assert data["series"][-7]["passenger_gwh"] == 64.83954
            assert abs(data["series"][-1]["passenger_gwh"] - 1.1 * 64.83954) < 1.0e-6
            expect(tab.get_by_text("64.83954", exact=True)).to_be_visible()
            assert len(data["vehicles"]) == 4
            tab.get_by_label("查看凭据").select_option("2024-04")
            expect(tab.get_by_text("渗透率与复算值不同", exact=False)).to_be_visible()
            tab.get_by_label("查看凭据").select_option("2026-11")
            expect(tab.get_by_text("装车量发布日期 2026-12-15")).to_be_visible()
        for width in (390, 1440):
            tab.set_viewport_size({"width": width, "height": 900})
            assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if shots:
                tab.screenshot(path=shots / (kind + str(width) + ".png"))
        with tab.expect_response("**/api/research/" + kind) as response:
            btn("保存实验").click()
        saved = response.value.json()
        assert saved["series"] == data["series"]
        ident = saved["id"]
        tab.get_by_text(f"查看报告 #{ident}", exact=False).click()
        dialog = tab.locator("dialog[open]")
        expect(dialog).to_contain_text(saved["vehicle"])
        for ext, name in (("md", "Markdown"), ("xlsx", "Excel")):
            with tab.expect_download() as dl:
                dialog.get_by_role("button", name=name, exact=True).click()
            download = dl.value
            assert download.suggested_filename == f"nev_run_{ident}." + ext
            if ext == "md":
                assert saved["vehicle"] in download.path().read_text("utf-8")
            else:
                with ZipFile(download.path()) as z:
                    assert z.testzip() is None
                    assert (
                        len(
                            [
                                k
                                for k in z.namelist()
                                if k.startswith("xl/worksheets/sheet")
                            ]
                        )
                        >= 4
                    )
        with tab.expect_response(f"**/api/forecast-runs/{ident}/rerun") as response:
            btn("按原输入重跑").click()
        new = response.value.json()["id"]
        assert new != ident
        expect(dialog).to_contain_text("重跑来源")
        print(kind, "saved", ident, "Markdown + Excel OK; rerun", new)
    expect(tab.locator("main .error,.toast.error")).to_have_count(0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--channel", default="chrome", choices=["chrome", "msedge", "chromium"]
    )
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=False)
    with server() as url, sync_playwright() as p:
        browser = p.chromium.launch(channel=args.channel, headless=True)
        print(args.channel, browser.version)
        tab = browser.new_page(viewport={"width": 1440, "height": 900})
        tab.set_default_timeout(25000)
        expect.set_options(timeout=15000)
        errors = []
        tab.on("console", lambda msg: errors.append(msg.text[:250]) if msg.type == "error" else None)
        tab.on("pageerror", lambda e: errors.append(str(e)))
        tab.on(
            "response",
            lambda r: errors.append((r.url, r.status)) if r.status >= 400 else None,
        )
        try:
            run(tab, url, args.shots)
            assert not errors, errors
        except Exception:
            print("Browser errors", errors, tab.locator("body").inner_text()[-550:])
            if args.shots:
                tab.screenshot(path=args.shots / "error.png")
            raise
        finally:
            browser.close()
