"""在临时库生成真实预测报告，核对筛选草稿、翻页以及另一用户撤回后的列表。"""

import argparse
import secrets
from urllib.parse import parse_qs, urlsplit

from browser_vue import account, btn, check_widths, response, server, visit
from playwright.sync_api import expect, sync_playwright

RUNS = "/api/forecast-runs"


def run(tab, url, password):
    api = tab.request
    auth = api.post(
        url + "/api/auth/login", data={"username": "test_reports", "password": password}
    ).json()
    headers = {"Authorization": "Bearer " + auth["token"], "X-NEV-Version": "extended"}
    digest = api.get(url + "/api/versions").json()["extended_digest"]
    ids = []
    for algorithm in ("季节性朴素", "移动平均"):
        created = api.post(
            url + "/api/forecast/reports",
            headers=headers,
            data={
                "vehicle": "Model Y",
                "algorithm": algorithm,
                "horizon": 3,
                "energy_type": "新能源汽车",
                "expected_digest": digest,
            },
        )
        assert created.ok, created.status
        ids.append(created.json()["id"])
    for _ in range(11):
        result = api.post(f"{url}{RUNS}/{ids[1]}/rerun", headers=headers)
        assert result.ok, result.status
        ids.append(result.json()["id"])

    def publish(rid, visible):
        result = api.patch(
            f"{url}/api/admin/forecast-runs/{rid}/publish",
            headers=headers,
            data={"published": visible},
        )
        assert result.ok, result.status

    for rid in ids:
        publish(rid, True)
    tab.goto(url + "/web/")
    account(tab, "test_reader", "Read1_" + secrets.token_hex(12))
    visit(tab, "reports", "main table tbody tr")
    rows = tab.locator("main table tbody tr")
    expect(rows).to_have_count(12)
    algorithm = tab.get_by_placeholder("全部算法")
    algorithm.fill("季节性朴素")
    status = tab.get_by_role("status").filter(has_text="筛选条件尚未应用")
    expect(status).to_be_visible()
    next_page = btn(tab, "下一页")
    second = response(tab, RUNS, next_page.click, auth=True)
    assert "algorithm" not in parse_qs(urlsplit(second.url).query)
    assert second.json()["total"] == 13 and second.json()["page"] == 2
    expect(rows).to_have_count(1)
    expect(algorithm).to_have_value("季节性朴素")
    check_widths(tab, "报告筛选与分页")
    filtered = response(tab, RUNS, btn(tab, "筛选").click, auth=True).json()
    assert filtered["page"] == 1 and filtered["total"] == 1
    assert filtered["items"][0]["id"] == ids[0]
    expect(status).to_have_count(0)
    detail = response(tab, f"{RUNS}/{ids[0]}", btn(tab, "详情").click, auth=True).json()
    assert not detail["can_rerun"] and not detail["summary_only"]
    expect(tab.locator("#singleReport")).to_be_visible()
    expect(tab.locator("dialog")).not_to_contain_text("缺少完整的输入校验记录")
    expect(btn(tab, "按原输入重跑")).to_have_count(0)
    btn(tab, "关闭").click()
    response(tab, RUNS, btn(tab, "重置").click, auth=True)
    expect(algorithm).to_have_value("")
    expect(next_page).to_be_enabled()
    publish(ids[0], False)
    reduced = response(tab, RUNS, next_page.click, auth=True).json()
    assert reduced["total"] == 12 and reduced["page"] == 1
    assert [row["id"] for row in reduced["items"]] == ids[:0:-1]
    expect(rows).to_have_count(12)
    expect(next_page).to_have_count(0)
    for visible in (True, False):
        if not visible:
            publish(ids[1], False)
        detail = response(tab, f"{RUNS}/{ids[-1]}", btn(tab, "详情").first.click, auth=True).json()
        assert detail["parent_id"] == ids[1] and detail["can_open_parent"] is visible
        source = tab.locator("dialog").get_by_role("button", name=f"实验 #{ids[1]}", exact=True)
        expect(source).to_have_count(int(visible))
        if not visible:
            expect(tab.locator("dialog")).to_contain_text("当前不可查看")
        btn(tab, "关闭").click()
    expect(tab.locator("main .error, .toast.error")).to_have_count(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=["chrome", "msedge", "chromium"], default="chrome")
    args = parser.parse_args()
    with server("test_reports") as (url, password), sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel)
        tab = browser.new_page(viewport={"width": 1440, "height": 900})
        expect.set_options(timeout=15000)
        errors = []
        tab.on("pageerror", lambda error: errors.append(str(error)))
        tab.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        tab.on("response", lambda r: errors.append((r.status, r.url)) if r.status >= 400 else None)
        try:
            run(tab, url, password)
            assert not errors, errors
            print("PASS 真实预测报告筛选草稿、翻页、四屏与跨账号撤回后的页码收缩")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
