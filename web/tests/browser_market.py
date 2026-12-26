"""市场检索和车型详情往返，使用临时 FastAPI 服务及真实销售数据。"""

import argparse
import csv
from urllib.parse import urlsplit

from browser_vue import btn, check_widths, kpis, response, server
from playwright.sync_api import expect, sync_playwright


def missing_version(tab, url):
    # 仅让版本配置缺失，销量接口保持真实。配置失败时不能请求全部历史或旧版本的起月。
    requests = []
    tab.on("request", lambda r: requests.append(urlsplit(r.url).path))
    for path, endpoint in (
        ("/?range=12", "/api/market/overview"),
        ("/analysis?tab=vehicle&range=12&start=2016-04&page=2", "/api/market/ranking"),
        ("/vehicle?vehicle=Model%20Y&range=12", "/api/market/vehicle"),
    ):
        tab.goto("about:blank")
        requests.clear()
        tab.route("**/api/versions", lambda route: route.fulfill(json={}))
        tab.goto(url + "/web/#" + path)
        alert = tab.locator("main .error").filter(has_text="版本信息读取失败")
        expect(alert).to_be_visible()
        assert not [s for s in requests if s.startswith("/api/market/")], requests
        expect(tab.locator("#kpiTotal,#vehicleProfile,#topTable,.rank-bars")).to_have_count(0)
        tab.unroute("**/api/versions")
        fresh = response(tab, endpoint, alert.get_by_role("button", name="重试").click).json()
        assert fresh["scope"]["start"] == "2025-11" and fresh["scope"]["months"] == 12
        if endpoint == "/api/market/ranking":
            assert fresh["page"] == 2


def custom_period(tab, url):
    # 扩展版近 12 个月恰从 2025-11 开始，固定起月不应被误判成滚动区间。
    tab.goto(url + "/web/")
    tab.locator("#kpiTotal").wait_for()
    overview = "/api/market/overview"
    ranking = "/api/market/ranking"
    custom = btn(tab, "自定义")
    start = tab.get_by_label("起始月份")
    end = tab.get_by_label("结束月份")
    versions = tab.locator("#dataVersion")
    response(tab, overview, lambda: custom.press("Enter"))
    expect(start).to_be_focused()
    expect(start).to_have_value("2025-11")
    response(tab, overview, lambda: end.select_option(""))
    expect(custom).to_have_attribute("aria-pressed", "true")
    response(tab, overview, lambda: start.select_option(""))
    expect(tab.get_by_role("group", name="自定义月份")).to_be_visible()
    response(tab, overview, lambda: start.select_option("2025-11"))
    check_widths(tab, "自定义月份")
    response(
        tab, ranking, tab.locator(".vehicle-leaders").get_by_role("link", name="完整排行").click
    )
    fixed = response(
        tab, ranking, lambda: versions.select_option("baseline"), version="baseline"
    ).json()
    scope = fixed["scope"]
    assert scope["start"] == "2025-11" and not scope["end"] and scope["months"] == 7
    assert response(tab, ranking, tab.reload, version="baseline").json() == fixed
    expect(start).to_have_value("2025-11")
    expect(end).to_have_value("")
    detail = response(
        tab, "/api/market/vehicle", tab.locator("button.share-bar").first.click, version="baseline"
    ).json()
    assert detail["scope"]["start"] == scope["start"]
    assert detail["kpis"]["total_sales"] == fixed["items"][0]["sales"]
    back = tab.get_by_role("link", name="车型排行", exact=True)
    assert response(tab, ranking, back.click, version="baseline").json() == fixed
    with tab.expect_download() as saved:
        response(
            tab, "/api/market/export.csv", tab.locator("#exportCsvBtn").click, version="baseline"
        )
    with saved.value.path().open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    assert len(rows) == fixed["total"]
    assert all(r["筛选起月"] == "2025-11" and r["筛选止月"] == "不限" for r in rows)
    assert sum(int(r["区间销量（辆）"]) for r in rows) == int(rows[0]["筛选范围总销量（辆）"])
    rolling = response(tab, ranking, btn(tab, "近 12 个月").click, version="baseline").json()
    assert rolling["scope"]["start"] == "2025-06" and rolling["scope"]["months"] == 12
    updated = response(tab, ranking, lambda: versions.select_option("extended")).json()
    assert updated["scope"]["start"] == "2025-11" and updated["scope"]["months"] == 12
    response(tab, ranking, tab.locator("#resetFiltersBtn").click)


def same_name(tab):
    # eπ007 在不同月份有不同能源、厂商和缺号记录。应用名称筛选应合计，进入明细则逐项区分。
    field = tab.locator("#scopeVehicle")
    candidates = response(tab, "/api/vehicles", lambda: field.fill("eΠ 007")).json()["items"]
    matches = [item for item in candidates if item["vehicle"] == "eπ007"]
    assert len(matches) > 1 and all(row["ambiguous"] for row in matches)
    option = tab.locator("#scopeVehicleOptions [role=option]").filter(has_text="eπ007")
    expect(option).to_have_count(1)
    expect(option).to_contain_text("按名称汇总")
    ranked = response(tab, "/api/market/ranking", option.click).json()
    assert ranked["scope"]["vehicle_ambiguous"]
    assert sum(row["sales"] for row in ranked["items"]) == sum(
        row["total_sales"] for row in matches
    )
    btn(tab, "图表").click()
    bars = tab.locator("button.share-bar")
    expect(bars).to_have_count(len(matches))
    missing_index = next(i for i, row in enumerate(ranked["items"]) if not row["vehicle_id"])
    missing = ranked["items"][missing_index]
    bar = bars.nth(missing_index)
    expect(bar).to_contain_text("编号 缺失")
    expect(bar).to_contain_text(missing["maker"])
    detail = response(tab, "/api/market/vehicle", bar.click).json()
    assert detail["vehicle_id"] is None and detail["maker"] == missing["maker"]
    assert detail["kpis"]["total_sales"] == missing["sales"]
    expect(tab.locator("main")).to_contain_text("暂停单车预测")
    response(tab, "/api/market/ranking", tab.get_by_role("link", name="车型排行", exact=True).click)
    expect(field).to_have_value("eπ007")
    electric = response(
        tab, "/api/market/ranking", lambda: tab.locator("#energyFilter").select_option("纯电动")
    ).json()
    assert electric["scope"]["vehicle"] == "eπ007"
    expected = [row for row in ranked["items"] if row["energy_type"] == "纯电动"]
    assert 0 < len(expected) < len(matches)
    assert [row["sales"] for row in electric["items"]] == [row["sales"] for row in expected]
    expect(bars).to_have_count(len(expected))
    response(tab, "/api/market/ranking", tab.locator("#resetFiltersBtn").click)


def run(tab, url):
    tab.goto(url + "/web/")
    tab.locator("#kpiTotal").wait_for()
    field = tab.locator("#scopeVehicle")
    options = response(tab, "/api/vehicles", lambda: field.fill("model y")).json()
    candidate = next(item for item in options["items"] if item["vehicle"] == "Model Y")
    expect(tab.locator("#scopeVehicleOptions")).to_contain_text("Model Y")
    selected = response(tab, "/api/market/overview", lambda: field.press("Enter")).json()
    assert selected["scope"]["vehicle"] == "Model Y"
    assert selected["kpis"]["total_sales"] == candidate["total_sales"] > 0
    kpis(tab, selected["kpis"])
    response(tab, "/api/market/overview", tab.locator("#resetFiltersBtn").click)
    manufacturer = tab.get_by_label("厂商", exact=True)
    response(tab, "/api/market/overview", lambda: manufacturer.select_option("比亚迪"))

    def rank(action):
        return response(tab, "/api/market/ranking", action).json()

    rank(tab.locator(".vehicle-leaders").get_by_role("link", name="完整排行").click)
    search = tab.locator("#rankSearch")
    search.fill("海")
    result = rank(lambda: search.press("Enter"))
    assert result["scope"]["maker"] == "比亚迪" and result["q"] == "海"
    bar = tab.locator("button.share-bar").first
    expect(bar).to_contain_text(result["items"][0]["energy_type"])
    check_widths(tab, "车型排行分项")
    back = tab.get_by_role("link", name="车型排行", exact=True)
    profile = tab.locator("#vehicleProfile")
    bar.click()
    expect(profile).to_contain_text(result["items"][0]["name"])
    assert rank(back.click) == result
    expect(manufacturer).to_have_value("比亚迪")
    expect(search).to_have_value("海")

    btn(tab, "表格").click()
    rank(btn(tab, "名称").click)
    rank(lambda: tab.get_by_label("每页条数").select_option("20"))
    second = rank(btn(tab, "下一页").click)
    assert second["page"] == 2 and second["page_size"] == 20
    assert second["sort"] == "name" and second["order"] == "asc"
    link = tab.locator("#topTable td:first-child a").first
    for action in (back.click, tab.go_back):
        expect(link).to_have_text(second["items"][0]["name"])
        link.click()
        expect(profile).to_contain_text(second["items"][0]["name"])
        assert rank(action) == second
    with tab.expect_download() as saved:
        response(tab, "/api/market/export.csv", tab.locator("#exportCsvBtn").click)
    with saved.value.path().open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    assert len(rows) == second["total"]
    assert all(r["厂商筛选"] == "比亚迪" and r["榜单搜索"] == "海" for r in rows)
    assert [r["车型"] for r in rows[20:40]] == [item["name"] for item in second["items"]]
    restored = rank(tab.locator("#resetFiltersBtn").click)
    assert restored["scope"]["maker"] is None and not restored["q"]
    assert restored["sort"] == "sales" and restored["page"] == 1 and restored["page_size"] == 10


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=["chrome", "msedge", "chromium"], default="chrome")
    args = parser.parse_args()
    with server("test_market") as (url, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel)
        tab = browser.new_page(viewport={"width": 1440, "height": 900})
        tab.set_default_timeout(30000)
        expect.set_options(timeout=15000)
        errors = []
        tab.on("pageerror", lambda error: errors.append(str(error)))
        tab.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        tab.on("response", lambda r: errors.append((r.status, r.url)) if r.status >= 400 else None)
        try:
            custom_period(tab, url)
            run(tab, url)
            same_name(tab)
            missing_version(tab, url)
            assert not errors, errors
            print(
                "PASS 自定义月份与滚动切版、市场检索、排序、分页、详情往返、全量导出、同名能源分项与相对月份重试"
            )
        finally:
            browser.close()


if __name__ == "__main__":
    main()
