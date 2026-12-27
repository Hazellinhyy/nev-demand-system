"""用隔离库生成真实单车归档，核对库存试算、导出和跨版本失效。"""

import argparse
import secrets
from urllib.parse import parse_qs, urlsplit

from browser_accessibility import AXE, audit
from browser_concurrency import GATE, count, hold, release
from browser_vue import account, btn, check_widths, logout, response, server, visit
from openpyxl import load_workbook
from playwright.sync_api import Page, expect, sync_playwright


def make_report(tab: Page):
    visit(tab, "forecast", "#historyChart .plot")
    response(
        tab,
        "/api/forecast/history",
        lambda: tab.locator("#dataVersion").select_option("baseline"),
        version="baseline",
        auth=True,
    )
    expect(tab.locator("#historyChart .plot")).to_be_visible()
    tab.locator("#horizonSelect").select_option("3")
    tab.locator("#algorithmSelect").select_option("移动平均")
    created = response(
        tab,
        "/api/forecast/reports",
        tab.locator("#generateForecastReport").click,
        version="baseline",
        auth=True,
    ).json()
    cells = tab.locator("#singleForecastTable tbody tr")
    expect(cells).to_have_count(3)
    months = cells.locator("td:first-child").all_inner_texts()
    market = [int(v.replace(",", "")) for v in cells.locator("td:last-child").all_inner_texts()]
    assert months == ["2026-06", "2026-07", "2026-08"]
    tab.locator("#outcomeVersion").select_option("extended")
    btn(tab, "展开试算").click()
    expect(tab.locator("#inventoryForm")).to_contain_text("当前版本与归档版本不同")
    return created["id"], months, market


def paste_plan(tab: Page, months: list[str]):
    tab.set_viewport_size({"width": 390, "height": 900})
    tab.get_by_text("从 Excel 粘贴月度计划", exact=True).click()
    draft = tab.locator("#inventoryPaste")
    apply = btn(tab, "应用粘贴内容")
    first, second, third = months
    source = f"{third}\t0\t0\r\n{first}\t0\t7\r\n{second}\t4\t"
    draft.fill(source)
    expect(tab.locator("#demand-" + first)).to_have_value("")
    expect(tab.locator("#inventoryForm button[type=submit]")).to_be_disabled()
    apply.click()
    expect(tab.locator("#demand-" + first)).to_have_value("7")
    expect(tab.locator("#demand-" + second)).to_have_value("")
    expect(tab.locator("#demand-" + third)).to_have_value("0")
    fields = tab.locator(".schedule input")
    original = fields.evaluate_all("fields => fields.map(x => x.value)")
    # 第一行会改动原值。后续任意行非法时，整组拒绝，不能部分套用。
    prefix = f"{first}\t81\t3\n{second}\t1\t1"
    for bad in (
        prefix,
        prefix + f"\n{third}\t7\t1\n{first}\t2\t2",
        prefix + "\n2026-13\t1\t1",
        prefix + f"\n{second}\t2\t2",
        prefix + f"\n{third}\t2",
        prefix + f"\n{third}\t2\t\t",
        prefix + f"\n{third}\t\t7",
        prefix + f"\n{third}\t-1\t1",
        prefix + f"\n{third}\t0\t=SUM(A1)",
        prefix + f"\n{third}\t0\t1.2",
        prefix + f"\n{third}\t100000001\t0",
    ):
        draft.fill(bad)
        apply.click()
        expect(tab.locator("#pasteError")).to_contain_text("原计划未改动")
        assert fields.evaluate_all("fields => fields.map(x => x.value)") == original
    draft.fill("月份\t确定到货\t门店需求\n" + source + "\n")
    apply.click()
    expect(draft).to_have_value("")
    expect(tab.locator("details.paste")).to_contain_text("已按月份应用 3 行计划")
    print("PASS 390px 粘贴带或不带表头的乱序三列，拒绝公式、缺行、多列及非法值且保留原计划")


def run(tab: Page, url: str, password: str):
    tab.add_init_script(GATE)
    tab.goto(url + "/web/")
    account(tab, "test_inventory", password, register=False)
    run_id, months, market = make_report(tab)
    endpoint = f"/api/forecast-runs/{run_id}/inventory-plan"
    form = tab.locator("#inventoryForm")
    submit = form.locator("button[type=submit]")
    export = btn(tab, "导出试算 Excel")
    opening = tab.locator("#openingMonth")
    stock = tab.locator("#openingStock")
    target = tab.locator("#targetStock")
    lead = tab.locator("#leadMonths")
    share = tab.locator("#sharePercent")
    totals = tab.locator("#inventoryTotals")
    opening.select_option(months[0])
    expect(form).to_contain_text("历史回放")
    for field in form.locator("input").all():
        expect(field).to_have_value("")
    submit.click()
    expect(stock).to_be_focused()
    stock.fill("2")
    target.fill("3")
    lead.fill("13")
    submit.click()
    expect(lead).to_be_focused()
    lead.fill("1")
    share.fill("0.1234567")
    submit.click()
    expect(share).to_be_focused()
    share.clear()
    tab.locator("#incoming-" + months[1]).fill("4")
    submit.click()
    expect(tab.locator("#incoming-" + months[0])).to_be_focused()
    btn(tab, "空白到货填 0").click()
    submit.click()
    expect(tab.locator("#demand-" + months[0])).to_be_focused()
    assert count(tab, endpoint) == 0
    print("PASS 初始经营参数留空，必填、提前期、份额精度校验阻止无效请求")

    share.fill("0.1")
    paste_plan(tab, months)
    assert count(tab, endpoint) == 0
    calculated = response(tab, endpoint, submit.click, auth=True)
    result = calculated.json()
    payload = calculated.request.post_data_json
    assert isinstance(payload, dict)
    assert payload["months"] == [
        {"month": months[0], "incoming": 0, "demand": 7},
        {"month": months[1], "incoming": 4, "demand": None},
        {"month": months[2], "incoming": 0, "demand": 0},
    ]
    assert result["run_id"] == run_id and result["version_changed"]
    assert [row["market_sales"] for row in result["rows"]] == market
    # 份额为千分之一，整数运算复核四舍五入。首月赶不及，第二月可从首月下单。
    demand = (market[1] + 500) // 1000
    assert demand > 4
    expected = [7 + demand, 5 + demand - 4, 3 + demand - 4, 5]
    assert [
        result[key] for key in ("total_demand", "total_shortage", "total_additional", "total_unmet")
    ] == expected
    expect(totals.locator("dd")).to_have_text([f"{n:,}" for n in expected])
    rows = tab.locator("#inventoryRows tr")
    expect(rows).to_have_count(3)
    expect(rows.first).to_contain_text("来不及")
    expect(rows.nth(1)).to_contain_text("份额估算")
    expect(rows.nth(1)).to_contain_text(months[0])
    expect(rows.last).to_contain_text("无需补货")
    check_widths(tab, "库存试算")
    tab.add_script_tag(path=AXE)
    assert sum(audit(tab, "reports 库存试算", width) for width in (1440, 390)) == 0
    tab.set_viewport_size({"width": 1440, "height": 900})
    print("PASS 原市场预测、份额估算、手填覆盖、提前期与独立库存滚存，四个宽度及无障碍扫描")

    def publish(action: str, next_action: str):
        tab.once("dialog", lambda dialog: dialog.accept())
        modal = tab.locator("dialog[open]")
        modal.get_by_role("button", name=action, exact=True).click()
        expect(modal.get_by_role("button", name=next_action, exact=True)).to_be_enabled()

    expected_inputs = form.locator("input").evaluate_all("fields => fields.map(x => x.value)")
    for action, next_action in (("发布报告", "撤回发布"), ("撤回发布", "发布报告")):
        publish(action, next_action)
        expect(form).to_be_visible()
        assert (
            form.locator("input").evaluate_all("fields => fields.map(x => x.value)")
            == expected_inputs
        )
        expect(totals.locator("dd")).to_have_text([f"{n:,}" for n in expected])
        expect(export).to_be_enabled()
    assert count(tab, endpoint) == 1
    print("PASS 同一报告发布和撤回保留全部输入、展开状态和已完成的试算，无重新计算")

    with tab.expect_download() as download:
        saved = response(tab, endpoint, export.click, auth=True)
    assert saved.request.post_data_json == payload
    assert parse_qs(urlsplit(saved.url).query) == {
        "format": ["xlsx"],
        "plan_digest": [result["plan_digest"]],
    }
    assert download.value.suggested_filename == f"nev_inventory_{run_id}.xlsx"
    with download.value.path().open("rb") as f:
        book = load_workbook(f, read_only=True, data_only=True)
        try:
            basis = {str(key): value for key, value in list(book["试算依据"].values)[1:]}
            assert basis["试算摘要"] == result["plan_digest"]
            assert basis["归档数据摘要"] == payload["expected_digest"]
            assert list(book["逐月计划"].values)[1:] == [
                (months[0], market[0], 7, "手填", 0, 5, 2, 0, None, 5, 0),
                (
                    months[1],
                    market[1],
                    demand,
                    "份额估算",
                    4,
                    demand - 4,
                    0,
                    demand - 1,
                    months[0],
                    0,
                    3,
                ),
                (months[2], market[2], 0, "手填", 0, 0, 3, 0, None, 0, 3),
            ]
        finally:
            book.close()
    print("PASS 试算与 Excel 请求体、归档摘要、试算摘要和 11 列逐月数据一致")

    hold(tab, endpoint)
    response(tab, endpoint, submit.click, auth=True)
    stock.fill("4")
    release(tab)
    expect(totals).to_have_count(0)
    expect(export).to_have_count(0)
    opening.select_option(months[1])
    expect(stock).to_have_value("")
    stock.fill("1")
    lead.fill("12")
    share.clear()
    tab.locator("#demand-" + months[1]).fill("9")
    manual = response(tab, endpoint, submit.click, auth=True).json()
    assert [r["month"] for r in manual["rows"]] == months[1:]
    assert all(r["manual"] for r in manual["rows"])
    assert manual["total_unmet"] == 4 and manual["total_additional"] == 0
    expect(totals).to_be_visible()
    tab.locator("#outcomeVersion").select_option("baseline")
    expect(totals).to_have_count(0)
    expect(export).to_have_count(0)
    expect(form).to_contain_text("请重新试算")
    expect(opening).to_have_value(months[1])
    expect(stock).to_have_value("1")
    expect(lead).to_have_value("12")
    expect(tab.locator("#demand-" + months[1])).to_have_value("9")
    btn(tab, "清空试算").click()
    for field in form.locator("input").all():
        expect(field).to_have_value("")
    print("PASS 编辑取消迟到响应、起月切换、纯手填需求、版本失效和清空")

    stock.fill("37")
    tab.locator("#inventoryPaste").fill("未应用的门店计划")
    publish("发布报告", "撤回发布")
    expect(stock).to_have_value("37")
    expect(tab.locator("#inventoryPaste")).to_have_value("未应用的门店计划")
    btn(tab, "关闭").click()
    expect(tab.locator("dialog[open]")).to_have_count(0)
    tab.goto(url + f"/web/#/reports?id={run_id}")
    btn(tab, "展开试算").click()
    for field in form.locator("input, textarea").all():
        expect(field).to_have_value("")
    expect(totals).to_have_count(0)
    print("PASS 关闭再打开同一报告，库存与未应用的粘贴草稿全部清空")
    stock.fill("37")
    other = tab.context.new_page()
    try:
        other.goto(url + "/web/")
        logout(other)
        expect(tab.locator("#inventoryPlan")).to_have_count(0)
        account(other, "inventory_viewer", secrets.token_urlsafe(18))
        expect(tab.locator(".identity b")).to_have_text("inventory_viewer")
    finally:
        other.close()
    tab.goto(url + f"/web/#/reports?id={run_id}")
    expect(tab.locator("#singleForecastTable")).to_be_visible()
    expect(tab.locator("#inventoryPlan")).to_have_count(0)
    print("PASS 另一标签页退出登录时销毁草稿，换普通用户可读发布报告但不可试算")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=["chrome", "msedge", "chromium"], default="chrome")
    args = parser.parse_args()
    with server("test_inventory") as (url, password), sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel)
        try:
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            tab = context.new_page()
            expect.set_options(timeout=15000)
            errors = []
            tab.on("pageerror", lambda error: errors.append(str(error)))
            tab.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
            tab.on(
                "response", lambda r: errors.append((r.status, r.url)) if r.status >= 400 else None
            )
            run(tab, url, password)
            assert not errors, errors
        finally:
            browser.close()


if __name__ == "__main__":
    main()
