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


def same_page_history(tab, url):
    # 同页深链接不重建组件。前进、后退、导出必须和地址中已提交的榜单条件一致。
    def rank(action):
        return response(tab, "/api/market/ranking", action).json()

    path = url + "/web/#/analysis?tab=vehicle&"
    search = tab.locator("#rankSearch")
    first = rank(lambda: tab.goto(path + "q=Model&sort=name&order=asc&view=table"))
    assert first["q"] == "Model" and first["sort"] == "name" and first["order"] == "asc"
    expect(search).to_have_value("Model")
    expect(tab.locator("#topTable td:first-child a")).to_have_text(
        [row["name"] for row in first["items"]]
    )
    second = rank(lambda: tab.goto(path + "q=比亚迪&page=2&page_size=20"))
    assert second["q"] == "比亚迪" and second["page"] == 2 and second["page_size"] == 20
    expect(search).to_have_value("比亚迪")
    expect(tab.locator("button.share-bar").first).to_contain_text(second["items"][0]["name"])
    assert rank(tab.go_back) == first
    expect(search).to_have_value("Model")
    with tab.expect_download() as saved:
        response(tab, "/api/market/export.csv", tab.locator("#exportCsvBtn").click)
    with saved.value.path().open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    assert len(rows) == first["total"] and all(r["榜单搜索"] == "Model" for r in rows)
    assert [r["车型"] for r in rows[:10]] == [item["name"] for item in first["items"]]
    assert rank(tab.go_forward) == second
    search.fill("未应用")
    btn(tab, "表格").click()
    expect(search).to_have_value("未应用")
    expect(tab.locator("#exportCsvBtn")).to_be_disabled()

    def switch(key, label):
        tab.keyboard.press(key)
        selected = tab.get_by_role("tab", name=label)
        expect(selected).to_be_focused()
        expect(selected).to_have_attribute("aria-selected", "true")
        expect(tab.get_by_role("tabpanel", name=label)).to_be_visible()

    tab.get_by_role("tab", name="车型销量").focus()
    switch("Home", "月度走势")
    switch("ArrowLeft", "能源结构")
    switch("ArrowRight", "月度走势")
    switch("End", "能源结构")
    switch("Home", "月度走势")
    reset = rank(lambda: switch("ArrowRight", "车型销量"))
    assert not reset["q"] and reset["page"] == 1 and reset["page_size"] == 10
    expect(search).to_have_value("")
    expect(tab.locator("#topTable")).to_be_visible()


def run(tab, url):
    tab.goto(url + "/web/")
    tab.locator("#kpiTotal").wait_for()
    field = tab.locator("#scopeVehicle")
    options = response(tab, "/api/vehicles", lambda: field.fill("model y")).json()
    candidate = next(item for item in options["items"] if item["vehicle"] == "Model Y")
    expect(tab.locator("#scopeVehicleOptions")).to_contain_text("Model Y")
    # 拼音输入法尚未结束选词时，方向键、回车与 Escape 都应由输入法处理。
    assert field.evaluate(
        """el => ['ArrowDown', 'Enter', 'Escape'].every(key => el.dispatchEvent(
          new KeyboardEvent('keydown', {key, isComposing: true, cancelable: true, bubbles: true})
        ))"""
    )
    expect(field).to_have_attribute("aria-expanded", "true")
    field.press("ArrowDown")
    expect(field).to_have_attribute("aria-activedescendant", "scope-option-0")
    selected = response(tab, "/api/market/overview", lambda: field.press("Enter")).json()
    assert selected["scope"]["vehicle"] == "Model Y"
    assert selected["kpis"]["total_sales"] == candidate["total_sales"] > 0
    kpis(tab, selected["kpis"])
    response(tab, "/api/market/overview", btn(tab, "清除车型").click)
    expect(field).to_be_focused()
    expect(field).to_have_value("")
    expect(field).to_have_attribute("aria-expanded", "false")
    assert field.get_attribute("aria-activedescendant") is None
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

    # 按动力和厂商逐层查看车型，再回到这份未筛选的榜单。
    layers = tab.locator("#marketLayers button")
    expect(layers).to_have_count(4)
    energy = layers.nth(1).locator("strong").inner_text()
    layers.nth(1).click()
    expect(tab.locator("#analysis-tab-maker")).to_have_attribute("aria-selected", "true")
    expect(tab.locator("#energyFilter")).to_have_value(energy)
    expect(tab.locator(".spinner")).to_have_count(0)
    name = layers.nth(2).locator("strong").inner_text()
    layers.nth(2).click()
    expect(tab.locator("#analysis-tab-vehicle")).to_have_attribute("aria-selected", "true")
    expect(manufacturer).to_have_value(name)
    btn(tab, "返回上层").click()
    expect(manufacturer).to_have_value("")
    expect(tab.locator("#analysis-tab-maker")).to_have_attribute("aria-selected", "true")
    btn(tab, "返回上层").click()
    expect(tab.locator("#energyFilter")).to_have_value(restored["scope"]["energy_type"])
    expect(btn(tab, "返回上层")).to_have_count(0)


def growth(tab, url):
    tab.goto(url + "/web/")
    tab.get_by_role("link", name="增长拆解").click()
    panel = tab.locator("#energyGrowth")
    expect(panel.locator(".summary")).to_contain_text("-11.13%")
    expect(panel.locator(".cohort")).to_contain_text("226 个车系")
    check_widths(tab, "动力增长贡献")
    btn(panel, "环比").click()
    expect(panel.locator(".insight")).to_contain_text("增加 889 辆")
    expect(panel.locator(".insight")).to_contain_text("减少 3,505 辆")
    btn(panel, "同车系").click()
    expect(panel.locator(".summary")).to_contain_text("+2.09%")
    btn(tab, "表格").click()
    row = panel.locator("tbody tr").filter(has_text="插电式混合动力")
    expect(row).to_contain_text("-3,505")
    check_widths(tab, "同车系动力明细")
    with tab.expect_download() as saved:
        response(tab, "/api/market/export.csv", tab.locator("#exportCsvBtn").click)
    with saved.value.path().open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    item = next(r for r in rows if r["能源类型"] == "插电式混合动力")
    assert item["对比方式"] == "环比" and item["样本口径"] == "同车系"
    assert int(item["销量增减（辆）"]) == -3505
    tab.goto(url + "/web/#/analysis?tab=growth&range=12")
    expand = btn(panel, "将起月扩展至 2025-10")
    expect(expand).to_be_visible()
    response(tab, "/api/market/overview", expand.click)
    expect(panel.locator(".summary")).to_contain_text("-11.13%")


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
            same_page_history(tab, url)
            growth(tab, url)
            missing_version(tab, url)
            assert not errors, errors
            print(
                "PASS 自定义月份与滚动切版、市场检索、排序、分页、详情往返、全量导出、同名能源分项与相对月份重试"
            )
        finally:
            browser.close()


if __name__ == "__main__":
    main()
