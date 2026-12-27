"""独立临时库，验证车型分析、滚动推荐、专题、单车报告与公开快照。"""

import argparse
import csv
from math import isclose, sqrt
from pathlib import Path
from urllib.parse import urlsplit

import openpyxl
from browser_vue import account, btn, check_widths, response, server, visit
from openpyxl.chart import LineChart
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
    expect(tab.locator("#holdoutScores tbody tr")).to_have_count(4)
    expect(tab.locator("#holdoutScores")).to_contain_text("季节修正加权均值")
    tab.locator("#independentCheck details summary").click()
    expect(tab.locator("#holdoutMonths tr")).to_have_count(12)
    assert data["periods"][3]["holdout"]["train_end"] < data["periods"][3]["holdout"]["months"][0]
    check_widths(tab, "recommendation", shots)
    tab.locator("#recommendation .periods button").nth(2).click()
    tab.locator("#useRecommendation").click()
    expect(tab.locator("#algorithmSelect")).to_have_value(data["algorithm"])
    result = response(tab, "/api/forecast", tab.locator("#forecastBtn").click, auth=True).json()
    assert (
        result["algorithm"] == data["algorithm"]
        and result["version_digest"] == data["version_digest"]
    )
    tab.locator("#horizonSelect").select_option("3")
    expect(tab.locator("#rollingResults")).to_have_count(0)
    expect(tab.locator("#oldPeriod")).to_be_visible()
    print("PASS 四周期滚动回测、推荐与单车预测", data["algorithm"])
    return data["algorithm"]


def single_report(tab, shots, algorithm):
    expect(tab.locator("#algorithmSelect")).to_have_value(algorithm)
    created = response(
        tab, "/api/forecast/reports", tab.locator("#generateForecastReport").click, auth=True
    ).json()
    rid = created["id"]
    dialog = tab.locator("dialog[open]")
    expect(tab.locator("#singleReport")).to_be_visible()
    expect(dialog).to_contain_text(algorithm)
    expect(dialog.locator(".plot")).to_be_visible()
    expect(dialog).to_contain_text("2027-01")
    pending = response(
        tab,
        f"/api/forecast-runs/{rid}/outcomes",
        dialog.locator("#checkOutcomes").click,
        auth=True,
    ).json()
    assert pending["paired"] == 0 and pending["metrics"] is None
    assert len(pending["points"]) == 3
    assert all(p["actual"] is None and p["error"] is None for p in pending["points"])
    expect(dialog.locator("#outcomeRows tr")).to_have_count(3)
    check_widths(tab, "single", shots)
    for label, ext in (("PDF", "pdf"), ("Excel", "xlsx"), ("Markdown", "md")):
        with tab.expect_download() as file:
            dialog.get_by_role("button", name=label, exact=True).click()
        assert file.value.suggested_filename == f"nev_run_{rid}." + ext
        if shots:
            file.value.save_as(shots / ("report." + ext))
        if ext == "xlsx":
            with file.value.path().open("rb") as f:
                book = openpyxl.load_workbook(f)
                # openpyxl 未公开工作表图表的读取接口，验证解析出的对象确为折线图。
                charts = getattr(book["预测报告"], "_charts", None)
                assert isinstance(charts, list) and any(isinstance(c, LineChart) for c in charts)
                values = list(book["月度销量"].values)[-3:]
                assert all(r[1] is None and r[2] is not None for r in values)
        elif ext == "pdf":
            assert file.value.path().read_bytes().startswith(b"%PDF-")
        else:
            assert algorithm in file.value.path().read_text("utf-8-sig")
    child = response(
        tab, f"/api/forecast-runs/{rid}/rerun", btn(tab, "按原输入重跑").click, auth=True
    ).json()
    assert child["id"] != rid
    expect(tab.locator("#singleReport")).to_be_visible()
    expect(dialog).to_contain_text("重跑来源")
    btn(tab, "关闭").click()
    expect(dialog).to_have_count(0)
    print("PASS 一键生成单车报告、PDF、Excel、Markdown 和原样本重跑")


def paired_report(tab, url, shots):
    visit(tab, "forecast", "#historyChart .plot")

    def switch(version):
        history = response(
            tab,
            "/api/forecast/history",
            lambda: tab.locator("#dataVersion").select_option(version),
            version=version,
            auth=True,
        ).json()
        assert history["vehicle"] == "Model Y" and history["version_key"] == version
        expect(tab.locator("#historyChart .plot")).to_be_visible()
        return dict(zip(history["history_labels"], history["history_values"], strict=True))

    initial = switch("baseline")
    assert max(initial) == "2026-05"
    tab.locator("#horizonSelect").select_option("3")
    tab.locator("#algorithmSelect").select_option("移动平均")
    created = response(
        tab,
        "/api/forecast/reports",
        tab.locator("#generateForecastReport").click,
        version="baseline",
        auth=True,
    ).json()
    rid = created["id"]
    dialog = tab.locator("dialog[open]")
    values = dialog.locator("#singleForecastTable tbody tr")
    expect(values).to_have_count(3)
    months = ["2026-06", "2026-07", "2026-08"]
    assert values.locator("td:first-child").all_inner_texts() == months
    predicted = [int(t.replace(",", "")) for t in values.locator("td:last-child").all_inner_texts()]
    btn(tab, "关闭").click()
    expect(dialog).to_have_count(0)
    visit(tab, "forecast", "#historyChart .plot")
    actual = switch("extended")
    assert max(actual) == "2026-10"
    tab.goto(f"{url}/web/#/reports?id={rid}")
    expect(values).to_have_count(3)
    assert [
        int(t.replace(",", "")) for t in values.locator("td:last-child").all_inner_texts()
    ] == predicted
    result = response(
        tab,
        f"/api/forecast-runs/{rid}/outcomes",
        dialog.locator("#checkOutcomes").click,
        auth=True,
    ).json()
    assert result["paired"] == 3
    expect(dialog.locator("#outcomeRows tr")).to_have_count(3)
    errors = [p - actual[m] for m, p in zip(months, predicted, strict=True)]
    for m, err, point in zip(months, errors, result["points"], strict=True):
        assert point["month"] == m and point["actual"] == actual[m] and point["error"] == err
    assert isclose(result["metrics"]["mae"], sum(map(abs, errors)) / 3, abs_tol=0.005)
    assert isclose(result["metrics"]["rmse"], sqrt(sum(e * e for e in errors) / 3), abs_tol=0.005)
    review = dialog.locator("#outcomeVersion")
    expect(review).to_have_value("extended")
    review.select_option("baseline")
    expect(dialog.locator("#outcomeRows")).to_have_count(0)
    expect(tab.locator("#dataVersion")).to_have_value("baseline")
    pending = response(
        tab,
        f"/api/forecast-runs/{rid}/outcomes",
        dialog.locator("#checkOutcomes").click,
        version="baseline",
        auth=True,
    ).json()
    assert pending["paired"] == 0 and pending["metrics"] is None
    assert pending["forecast_digest"] == result["forecast_digest"] == pending["version_digest"]
    review.select_option("extended")
    expect(dialog.locator("#outcomeRows")).to_have_count(0)
    restored = response(
        tab,
        f"/api/forecast-runs/{rid}/outcomes",
        dialog.locator("#checkOutcomes").click,
        auth=True,
    ).json()
    assert restored["points"] == result["points"]
    assert [
        int(t.replace(",", "")) for t in values.locator("td:last-child").all_inner_texts()
    ] == predicted
    if shots:
        expect(tab.locator(".toast")).to_have_count(0, timeout=12000)
        dialog.locator(".outcomes").screenshot(path=shots / "report-check.png")
    check_widths(tab, "outcomes", shots)
    btn(tab, "关闭").click()
    expect(dialog).to_have_count(0)
    print("PASS 切换版本保留单车原预测，复核三个月后到实绩、逐月偏差、MAE 和 RMSE")


def study(tab, shots):
    visit(tab, "compare", "#compareBtn")
    window_panel = tab.locator("#rollingStudy")
    windows = response(
        tab,
        "/api/forecast/recommendation/windows",
        window_panel.locator("summary").first.click,
        auth=True,
    )
    assert len(windows.json()["windows"]) == 9
    expect(tab.locator("#windowScores tr")).to_have_count(5)
    expect(tab.locator("#windowSample")).to_contain_text("3,366")
    expect(tab.locator("#windowChart .plot")).to_be_visible()
    tab.locator("#windowComparator").select_option("legacy")
    expect(window_panel).to_contain_text("9 期的 MAE 低于原八模型选优")
    tab.locator("#windowPeriod").select_option("2026-02")
    expect(tab.locator("#windowSample")).to_contain_text("486")
    with tab.expect_download() as package:
        window_panel.get_by_role("button", name="下载逐车预测与实绩").click()
    assert package.value.path().read_bytes() == windows.body()
    tab.locator("#windowPeriod").select_option("")
    if shots:
        expect(tab.locator(".toast")).to_have_count(0, timeout=12000)
        window_panel.screenshot(path=shots / "windows-check.png")
    check_widths(tab, "windows", shots)
    window_panel.locator("summary").first.click()
    print("PASS 九个非重叠窗口、五种方法、切换统计与原始预测下载")
    result = response(
        tab,
        "/api/forecast/recommendation/study",
        tab.locator("#modelStudy summary").first.click,
        auth=True,
    )
    data = result.json()
    panel = tab.locator("#modelStudy")
    expect(tab.locator("#cohortScores tbody tr")).to_have_count(3)
    expect(tab.locator("#studyRecords tr")).to_have_count(10)
    panel.get_by_role("button", name="下一页").click()
    tab.locator("#studyStatus").select_option("unmatched")
    expect(panel.locator("nav")).to_contain_text("第 1 / 2 页")
    panel.get_by_role("button", name="重置明细").click()
    tab.locator("#studyQuery").fill("Model Y")
    expect(tab.locator("#studyRecords tr")).to_have_count(1)
    panel.get_by_role("button", name="逐月核对").click()
    expect(tab.locator("#pairedMonths tr")).to_have_count(3)
    expect(tab.locator("#pairedMonths tr").first).to_contain_text("38,654")
    check_widths(tab, "paired", shots)
    btn(tab, "关闭").click()
    with tab.expect_download() as attachment:
        panel.get_by_role("button", name="下载完整实验").click()
    assert attachment.value.path().read_bytes() == result.body()
    assert len(data["records"]) == 176 and data["summary"]["counts"]["paired"] == 158
    if shots:
        expect(tab.locator(".toast")).to_have_count(0, timeout=12000)
        panel.screenshot(path=shots / "study-check.png")
    panel.scroll_into_view_if_needed()
    check_widths(tab, "study", shots)
    print("PASS 多车检验完整档案、未配对记录、逐月数据与四屏展示")


def peer_trial(tab, shots):
    visit(tab, "compare", "#compareBtn")
    archive = response(
        tab,
        "/api/forecast/recommendation/windows",
        tab.locator("#peerStudy > summary").click,
        auth=True,
    )
    frozen = archive.json()["pending"]
    expect(tab.locator("#peerFinding")).to_contain_text("9 期中的 4 期")
    expect(tab.locator("#peerExclusions tr")).to_have_count(4)
    omitted = tab.locator("#peerExclusions tr").filter(has_text="11 月")
    for text in ("853", "1,151.373", "1,105.867"):
        expect(omitted).to_contain_text(text)
    expect(tab.locator("#peerScores tr")).to_have_count(4)
    expect(tab.locator("#peerAdditional tr")).to_have_count(4)
    expect(tab.locator("#peerChart .plot")).to_be_visible()
    expect(tab.locator("#peerWindows tr")).to_have_count(9)
    for method, count in (("stable", 5), ("average", 6), ("weighted", 4)):
        tab.locator("#peerComparator").select_option(method)
        expect(tab.locator("#peerWindows .tag.good")).to_have_count(count)
    with tab.expect_download() as file:
        tab.locator("#peerDownload").click()
    assert file.value.path().read_bytes() == archive.body()
    expect(tab.locator("#peerRecords tr")).to_have_count(10)
    tab.locator("#peerQuery").fill("model y")
    expect(tab.locator("#peerRecords tr")).to_have_count(1)
    target = next(r for r in frozen["records"] if r["vehicle"] == "Model Y")
    for value in target["peer"]:
        expect(tab.locator("#peerRecords")).to_contain_text(f"{value:,.3f}".rstrip("0").rstrip("."))
    tab.locator("#peerStudy").scroll_into_view_if_needed()
    check_widths(tab, "peer", shots)
    tab.locator("#peerTrial").click()
    expect(tab.locator("#historyChart .plot")).to_be_visible()
    expect(tab.locator("#horizonSelect")).to_have_value("3")
    expect(tab.locator("#algorithmSelect")).to_have_value("车群季节修正")
    tab.locator("#horizonSelect").select_option("6")
    expect(tab.locator("#forecastBtn")).to_be_disabled()
    tab.locator("#horizonSelect").select_option("3")
    result = response(tab, "/api/forecast", tab.locator("#forecastBtn").click, auth=True).json()
    assert result["peer_inputs"]["fit"] == frozen["calibration"]
    assert result["forecast_values"] == [round(v) for v in target["peer"]]
    tab.locator("#peerEvidence summary").click()
    expect(tab.locator("#peerEvidence tbody tr")).to_have_count(2)
    check_widths(tab, "peer-forecast", shots)
    comparison = response(
        tab, "/api/forecast/recommendation", tab.locator("#recommendBtn").click, auth=True
    ).json()
    test = next(p["holdout"] for p in comparison["periods"] if p["horizon"] == 3)
    for key, value in test["metrics"]["peer"].items():
        assert result["metrics"][key] == value
    expect(tab.locator("#holdoutScores tbody tr")).to_have_count(5)
    expect(tab.locator("#holdoutScores")).to_contain_text("车群季节修正")
    tab.locator("#algorithmSelect").select_option("移动平均")
    tab.locator("#tryPeer").click()
    expect(tab.locator("#algorithmSelect")).to_have_value("车群季节修正")
    expect(tab.locator("#algorithmSelect")).to_be_focused()
    print("PASS 车群实验九期、对照切换、归档下载、封存值试算与单车留出评分一致")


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
            expect(tab.locator("#multiAblation tr")).to_have_count(4)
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


def offline(tab, shots):
    visit(tab, "updates", "#carBtn")
    row = tab.locator('tr[data-snapshot="2026-10"]').filter(has_text="下载离线包").first
    row.get_by_role("button", name="复核快照").click()
    expect(row).to_contain_text("1,647,263")
    with tab.expect_download() as file:
        row.get_by_role("button", name="下载离线包").click()
    assert file.value.suggested_filename == "2026-10.nev-sales.json"
    tab.locator("#offlineInbox summary").first.click()
    for state in ("等待离线更新", "已经暂存"):
        tab.locator("#packageFile").set_input_files(file.value.path())
        response(
            tab, "/api/update-center/offline-packages", btn(tab, "校验并暂存").click, auth=True
        )
        expect(tab.locator("#stagedResult")).to_contain_text(state)
    tab.locator("#scheduleEnabled").check()
    tab.locator("#updateMode").select_option("offline")
    cfg = response(tab, "/api/update-center/schedule", btn(tab, "保存计划").click, auth=True).json()
    assert cfg["enabled"] and cfg["update_mode"] == "offline"
    response(tab, "/api/update-center/run/offline", btn(tab, "立即离线更新").click, auth=True)
    expect(tab.locator("tr").filter(has_text="本机离线销量更新").first).to_contain_text(
        "未重复入库"
    )
    tab.locator("#offlineInbox").scroll_into_view_if_needed()
    check_widths(tab, "offline", shots)
    print("PASS 快照复核、导入同一离线包、启用纯离线计划和任务终态")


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
            algorithm = recommendation(tab, args.shots)
            single_report(tab, args.shots, algorithm)
            study(tab, args.shots)
            research(tab, args.shots)
            paired_report(tab, url, args.shots)
            offline(tab, args.shots)
            peer_trial(tab, args.shots)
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
