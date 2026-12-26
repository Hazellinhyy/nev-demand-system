"""独立临时库，验证车型分析、滚动推荐、专题、单车报告与公开快照。"""

import argparse
import csv
from pathlib import Path
from urllib.parse import urlsplit

from browser_vue import account, btn, check_widths, response, server, visit
from playwright.sync_api import expect, sync_playwright


def vehicle_and_brand(tab, shots):
    first = tab.locator("#topVehicles tr").first
    name = first.locator("td:nth-child(2) a").first.inner_text()
    sales = int(first.locator("td:nth-child(5)").inner_text().replace(",", ""))
    detail = response(tab, "/api/market/vehicle", first.locator("a").first.click, auth=True).json()
    assert detail["kpis"]["total_sales"] == sales == sum(r["sales"] for r in detail["monthly"])
    assert name == detail["vehicle"] == "Model Y"
    expect(tab.locator("#vehicleProfile")).to_contain_text(name)
    expect(tab.locator("#vehicleTrend .plot")).to_be_visible()
    tab.get_by_label("趋势指标").select_option("share")
    btn(tab, "表格").click()
    expect(tab.locator("#vehicleMonths tr")).to_have_count(12)
    btn(tab, "下一页").click()
    expect(tab.locator("#vehicleMonths tr").first).to_contain_text(detail["monthly"][-13]["month"])
    btn(tab, "图表").click()
    tab.get_by_label("趋势指标").select_option("sales")
    tab.get_by_label("预测周期").select_option("3")
    pred = response(tab, "/api/forecast", tab.locator("#vehiclePredict").click, auth=True).json()
    assert pred["version_digest"] == detail["meta"]["version_digest"]
    assert len(pred["forecast_values"]) == 3
    expect(tab.locator("#vehicleForecast .plot")).to_be_visible()
    if shots:
        expect(tab.locator(".toast")).to_have_count(0)
    tab.evaluate("window.scrollTo(0,0)")
    check_widths(tab, "vehicle", shots)
    visit(tab, "analysis", "#monthlyChart .plot")
    brands = response(
        tab, "/api/market/ranking", tab.get_by_role("tab", name="品牌销量").click, auth=True
    ).json()
    assert brands["dim"] == "brand"
    btn(tab, "表格").click()
    expect(tab.locator("#topTable tr").first).to_contain_text(brands["items"][0]["name"])
    with tab.expect_download() as download:
        tab.locator("#exportCsvBtn").click()
    with download.value.path().open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == brands["total"] and rows[0]["品牌"] == brands["items"][0]["name"]
    assert sum(int(r["区间销量（辆）"]) for r in rows) == detail["kpis"]["market_sales"]
    check_widths(tab, "brands", shots)
    tab.get_by_role("tab", name="车型销量").click()
    tab.locator("#topTable tr").first.locator("td:first-child a").click()
    expect(tab.locator("#vehicleProfile")).to_contain_text(name)
    print("PASS 车型详情与预测、品牌榜及完整 CSV、四屏宽")


def recommendation(tab, shots):
    visit(tab, "forecast", "#historyChart .plot")
    data = response(
        tab, "/api/forecast/recommendation", tab.locator("#recommendBtn").click, auth=True
    ).json()
    assert data["algorithm"] and [p["horizon"] for p in data["periods"]] == [1, 3, 6, 12]
    expect(tab.locator("#rollingResults tr")).to_have_count(len(data["periods"][2]["results"]))
    expect(tab.locator("#rollingChart .plot")).to_be_visible()
    tab.locator("#recommendation .periods button").last.click()
    expect(tab.locator("#recommendation .periods button").last).to_have_attribute(
        "aria-pressed", "true"
    )
    check_widths(tab, "recommendation", shots)
    tab.locator("#useRecommendation").click()
    expect(tab.locator("#algorithmSelect")).to_have_value(data["algorithm"])
    result = response(tab, "/api/forecast", tab.locator("#forecastBtn").click, auth=True).json()
    assert (
        result["algorithm"] == data["algorithm"]
        and result["version_digest"] == data["version_digest"]
    )
    tab.locator("#horizonSelect").select_option("3")
    expect(tab.locator("#rollingResults")).to_have_count(0)
    print("PASS 四周期滚动回测、推荐与单车预测", data["algorithm"])


def research(tab, shots):
    visit(tab, "research", "form.panel")
    for i in range(2):
        tab.get_by_label("研究档案").select_option(index=i)
        response(tab, "/api/research/rolling", btn(tab, "运行预览").click, auth=True)
        value = response(tab, "/api/research/rolling", btn(tab, "保存实验").click, auth=True).json()
        assert value["id"]
        expect(tab.get_by_text("查看报告 #", exact=False)).to_be_visible()
    btn(tab, "实验指标对比").click()
    checks = tab.locator("#metricRuns input")
    expect(checks).to_have_count(2)
    checks.first.check()
    checks.last.check()
    expect(tab.locator("#metricComparison tr")).to_have_count(2)
    check_widths(tab, "metrics", shots)
    for title, area in [("多车型预测对比", "multi"), ("电池需求情景", "scenario")]:
        btn(tab, title).click()
        value = response(
            tab, "/api/research/comparison", tab.locator("#runResearchComparison").click, auth=True
        ).json()
        assert len(value["vehicles"]) == 4 and len(value["months"]) == 6
        expect(tab.locator("#" + area + "Chart .plot")).to_be_visible()
        if area == "multi":
            expect(tab.locator("#multiScores tr")).to_have_count(8)
            expect(tab.locator("#multiPoints tr")).to_have_count(24)
        else:
            expect(tab.locator("#scenarioTotals tr")).to_have_count(3)
            expect(tab.locator("#scenarioPoints tr")).to_have_count(24)
            tab.locator("#scenarioChoice").select_option("optimistic")
            for item in value["scenarios"]:
                assert item["gwh"] is not None
                assert (
                    abs(item["gwh"] - sum(p["sales"] * p["kwh"] / 1e6 for p in item["points"]))
                    < 1e-7
                )
        check_widths(tab, area, shots)
    tab.locator("#scenarioChange").fill("15")
    expect(tab.locator("#scenarioTotals")).to_have_count(0)
    print("PASS 实验归档指标对照、四车型预测、三情景电量复算")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default="chromium")
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    with server("grad_admin") as (url, secret), sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel, headless=True)
        tab = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        tab.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        tab.on("pageerror", lambda err: errors.append(str(err)))
        tab.on(
            "response",
            lambda r: errors.append((r.status, urlsplit(r.url).path)) if r.status >= 400 else None,
        )
        tab.set_default_timeout(90000)
        expect.set_options(timeout=30000)
        try:
            tab.goto(url + "/web/")
            tab.locator("#kpiTotal").wait_for()
            tab.locator("#topVehicles tr").first.locator("a").first.click()
            expect(tab.locator("#vehicleProfile")).to_be_visible()
            expect(tab.locator("#vehiclePredict")).to_have_count(0)
            visit(tab, "", "#kpiTotal")
            account(tab, "grad_admin", secret, register=False)
            vehicle_and_brand(tab, args.shots)
            recommendation(tab, args.shots)
            research(tab, args.shots)
            assert not errors, errors
        except Exception:
            if args.shots:
                tab.screenshot(path=args.shots / "failure.png")
            print("浏览器异常", errors)
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    main()
