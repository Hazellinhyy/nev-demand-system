"""能源补证界面，隔离数据库验证两版、筛选、导出、原材料摘要和四种屏宽。"""

import argparse
import csv
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

from browser_vue import (
    ROOT,
    account,
    check_widths,
    downloaded,
    product_copy,
    response,
    server,
    visit,
)
from playwright.sync_api import expect, sync_playwright

URL = "/api/data-quality/energy-review"


def read_csv(tab, selector):
    path = downloaded(tab, tab.locator(selector))
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def check_panel(tab, area, shots):
    check_widths(tab, area)
    if not shots:
        return
    expect(tab.locator(".toast")).to_have_count(0)
    for width in (1440, 1024, 768, 390):
        tab.set_viewport_size({"width": width, "height": 900})
        # 前面的质量概览随宽度换行，重新定位到试算面板。
        tab.locator("#energyReview").evaluate(
            "el => window.scrollBy(0,el.getBoundingClientRect().top-72)"
        )
        expect(tab.locator("#energyReviewQuery")).to_be_in_viewport()
        tab.screenshot(path=shots / f"{area}-{width}.png")
    tab.set_viewport_size({"width": 1440, "height": 900})


def review(tab, shots):
    visit(tab, "quality", "#qualityGrid")
    panel = tab.locator("#energyReview")
    toggle = tab.locator("#energyReview > summary")
    initial = response(tab, URL, toggle.click, auth=True).json()
    assert initial["summary"]["rows"] == 71717
    assert initial["summary"]["matched"] == 48161
    assert initial["total"] == 23556
    expect(panel).to_contain_text("67.15%")
    expect(panel).to_contain_text("67.57%")
    expect(panel).to_contain_text("68.18%")
    expect(panel).to_contain_text("77.33%")
    panel.locator("#reviewMonths summary").click()
    months = panel.get_by_role("table", name="逐月补证影响").locator("tbody tr")
    expect(months).to_have_count(len(initial["monthly"]))
    expect(months.last).to_contain_text("2026-10")
    expect(months.last).to_contain_text("79.97%")
    expect(months.last).to_contain_text("95.87%")
    product_copy(tab)
    panel.scroll_into_view_if_needed()
    check_panel(tab, "energy-review", shots)

    manifest = downloaded(tab, panel.get_by_role("link", name="下载版本与证据校验清单"))
    sources = json.loads(manifest.read_text("utf-8"))
    assert sources == {
        k: initial[k] for k in ("sources", "version_key", "version_digest", "review_digest")
    }
    assert len(sources["sources"]) == 5
    for name, expected in sources["sources"].items():
        with (ROOT / "evidence/full" / name).open("rb") as f:
            actual = hashlib.sha256()
            for block in iter(lambda: f.read(1024 * 1024), b""):
                actual.update(block)
            assert actual.hexdigest() == expected, name

    q = tab.locator("#energyReviewQuery")
    kind = tab.locator("#energyReviewKind")
    records = panel.get_by_role("table", name="待核验记录逐行证据").locator("tbody tr")
    response(tab, URL, lambda: kind.select_option("pending"), auth=True)
    gap = panel.locator("#energyReviewGap")
    early = response(tab, URL, lambda: gap.select_option("early"), auth=True).json()
    assert early["summary"] == initial["summary"] and early["total"] == 8005
    expect(panel.locator("#reviewPending")).to_contain_text("45,237,378 辆")
    expect(records.first).to_contain_text("不倒填")
    records.first.locator("summary").click()
    expect(records.first.locator(".basis small")).to_contain_text("能源证据.csv 第1201行")
    check_widths(tab, "待核验原因和历史定位")
    missing = response(tab, URL, lambda: gap.select_option("missing"), auth=True).json()
    assert missing["total"] == 3356
    gaps = read_csv(tab, "#reviewRecords")
    assert len(gaps) == missing["total"]
    assert {r["待核验原因"] for r in gaps} == {"缺少有效时间依据"}
    assert sum(int(r["销量（辆）"]) for r in gaps) == 4192701
    q.fill("深蓝S07")
    expect(tab.locator("#reviewRecords")).to_be_disabled()
    expect(tab.locator("#reviewMonthly")).to_be_disabled()
    result = response(tab, URL, lambda: q.press("Enter"), auth=True).json()
    assert result["summary"]["direct"] == 13
    expect(gap).to_have_value("")
    direct = response(tab, URL, lambda: kind.select_option("direct"), auth=True).json()
    assert direct["summary"] == result["summary"] and direct["total"] == 13
    expect(records).to_have_count(10)
    expect(records.first).to_contain_text("#63178")
    expect(records.first).to_contain_text("#63417")
    expect(records.first).to_contain_text("新能源（多种动力）")
    records.first.locator("summary").click()
    expect(records.first.locator(".basis small")).to_contain_text("实采来源索引.csv 第22448行")
    check_widths(tab, "实采来源定位")
    response(tab, URL, panel.get_by_role("button", name="下一页").click, auth=True)
    expect(records).to_have_count(3)
    sort = panel.get_by_role("button", name="月份", exact=True)
    sorted_rows = response(tab, URL, sort.click, auth=True).json()
    assert sorted_rows["page"] == 1
    expect(records).to_have_count(10)
    detail = read_csv(tab, "#reviewRecords")
    assert len(detail) == 13
    assert [r["月份"] for r in detail] == sorted(r["月份"] for r in detail)
    assert {r["补证类别"] for r in detail} == {"同名同厂"}
    assert {r["车系"] for r in detail} == {"深蓝S07"}
    assert {r["补证试算摘要"] for r in detail} == {initial["review_digest"]}
    assert sum(int(r["销量（辆）"]) for r in detail) == 89182
    assert {r["来源定位"] for r in detail} == {direct["items"][0]["trace"]}
    monthly = read_csv(tab, "#reviewMonthly")
    assert len(monthly) == len(direct["monthly"])
    assert sum(int(m["同名同厂新增新能源（辆）"]) for m in monthly) == 89182
    assert sum(int(m["销量记录"]) for m in monthly) == direct["summary"]["rows"]
    assert {m["版本摘要"] for m in monthly} == {initial["version_digest"]}

    page_size = panel.get_by_label("每页条数")
    full = response(tab, URL, lambda: page_size.select_option("20"), auth=True).json()
    assert full["page_size"] == 20
    expect(records).to_have_count(13)
    q.fill("理想L6")
    panel.get_by_label("开始月").select_option("2024-04")
    panel.get_by_label("结束月").select_option("2024-06")
    response(tab, URL, panel.get_by_role("button", name="查询试算").click, auth=True)
    expect(tab.locator("#reviewRecords")).to_be_disabled()
    result = response(tab, URL, lambda: kind.select_option("alias"), auth=True).json()
    assert result["total"] == 3 and result["summary"]["matched"] == 0
    expect(records.first).to_contain_text("#59697")
    expect(months).to_have_count(3)
    product_copy(tab)
    check_panel(tab, "energy-filter", shots)
    reset = response(tab, URL, panel.get_by_role("button", name="重置").click, auth=True).json()
    assert reset["summary"] == initial["summary"]
    expect(q).to_have_value("")
    expect(kind).to_have_value("all")
    tab.locator("#dataVersion").select_option("baseline")
    expect(tab.locator("#qualityGrid")).to_contain_text("45,681 / 68,641")
    base = response(tab, URL, toggle.click, version="baseline", auth=True).json()
    assert base["version_digest"] != initial["version_digest"]
    assert base["review_digest"] != initial["review_digest"]
    expect(panel).to_contain_text("66.55%")
    expect(panel).to_contain_text("66.99%")
    expect(panel).to_contain_text("67.55%")
    expect(panel).to_contain_text("76.47%")
    expect(tab.locator("main .error, .toast.error")).to_have_count(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default="chromium")
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    with server("review_admin") as (url, secret), sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel, headless=True)
        tab = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        tab.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        tab.on("pageerror", lambda err: errors.append(str(err)))
        tab.on(
            "response",
            lambda r: errors.append((r.status, urlsplit(r.url).path)) if r.status >= 400 else None,
        )
        tab.set_default_timeout(30000)
        expect.set_options(timeout=20000)
        try:
            tab.goto(url + "/web/")
            tab.locator("#kpiTotal").wait_for()
            visit(tab, "quality", "#qualityGrid")
            expect(tab.locator("#energyReview")).to_have_count(0)
            visit(tab, "", "#kpiTotal")
            account(tab, "review_admin", secret, register=False)
            review(tab, args.shots)
            assert not errors, errors
            print(
                "PASS 能源补证两版、五份实采文件校验、月份与车系、类别、翻页、排序、两种完整 CSV 和四屏宽"
            )
        except Exception:
            if args.shots:
                tab.screenshot(path=args.shots / "failure.png")
            print("浏览器异常", errors)
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    main()
