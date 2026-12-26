"""跨终端权限、计划并发、错版响应和受限入口。使用真实临时服务和独立会话。"""

import argparse
import secrets
from urllib.parse import urlencode, urlsplit

from browser_concurrency import sign_in_at_prompt
from browser_vue import account, btn, check_widths, response, server, visit
from playwright.sync_api import expect, sync_playwright

NAME = "review_admin"
SAVE = "/api/update-center/schedule"


def plans(admin, second, url, password):
    for tab in (admin, second):
        tab.goto(url + "/web/")
        account(tab, NAME, password, register=False)
        visit(tab, "updates", "#saveScheduleBtn")
    second.locator("#hours").fill("96")
    admin.locator("#hours").fill("72")
    admin.locator("#updateMode").select_option("offline")
    admin.locator("#scheduleEnabled").uncheck()
    saved = response(admin, SAVE, admin.locator("#saveScheduleBtn").click, auth=True).json()
    with second.expect_response("**" + SAVE) as conflict:
        second.locator("#saveScheduleBtn").click()
    assert conflict.value.status == 409
    expect(second.locator("#scheduleConflict")).to_contain_text("仅离线 · 72 小时")
    expect(second.locator("#hours")).to_have_value("96")
    expect(second.locator("#saveScheduleBtn")).to_be_disabled()
    check_widths(second, "更新计划冲突")
    btn(second, "载入最新计划并放弃草稿").click()
    expect(second.locator("#hours")).to_have_value("72")
    expect(second.locator("#scheduleConflict")).to_have_count(0)
    second.locator("#hours").fill("96")
    result = response(second, SAVE, second.locator("#saveScheduleBtn").click, auth=True)
    assert result.json()["schedule_version"] == saved["schedule_version"] + 1
    admin.reload()
    expect(admin.locator("#hours")).to_have_value("96")
    print("PASS 双终端计划冲突、草稿保留、核对后再保存与四屏布局")


def revisit(tab, status=200):
    tab.bring_to_front()
    with tab.expect_response("**/api/auth/me") as me:
        tab.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    assert me.value.status == status


def roles(admin, tab, url):
    tab.goto(url + "/web/")
    account(tab, "review_viewer", secrets.token_urlsafe(18))
    headers = {
        "Authorization": "Bearer " + admin.evaluate("localStorage.getItem('nev_auth_token')")
    }
    users = url + "/api/admin/users"

    def change(**values):
        current = admin.request.get(users + "?q=review_viewer", headers=headers).json()["items"][0]
        changed = admin.request.patch(
            f"{users}/{current['id']}",
            headers=headers,
            data={"version": current["version"], **values},
        )
        assert changed.ok, changed.status

    change(role="analyst")
    revisit(tab)
    expect(tab.locator(".topbar .identity")).to_contain_text("分析员")
    visit(tab, "forecast", "#historyChart .plot")
    change(role="viewer")
    revisit(tab)
    expect(tab.locator("#kpiTotal")).to_be_visible()
    expect(tab.locator("#vehicleInput")).to_have_count(0)
    expect(tab.locator(".topbar .identity")).to_contain_text("普通用户")
    change(is_active=False)
    revisit(tab, 401)
    expect(tab.locator("#openAuthBtn")).to_be_visible()
    assert tab.evaluate("localStorage.getItem('nev_auth_token')") is None
    print("PASS 跨客户端授予、撤销权限与停用，无需用户先执行受限操作")


def snapshots(tab, url, secret):
    versions = tab.request.get(url + "/api/versions").json()
    assert versions["baseline_digest"] != versions["extended_digest"]
    seen = []

    def first_read(route):
        # 首次只切换请求的版本头，模拟错序的真实基线响应。
        baseline = route.fetch(headers={**route.request.headers, "x-nev-version": "baseline"})
        assert baseline.json()["version_key"] == "baseline"
        route.fulfill(response=baseline)

    def collect(res):
        if urlsplit(res.url).path == "/api/filters":
            seen.append(res)

    tab.route("**/api/filters", first_read, times=1)
    tab.on("response", collect)
    params = urlencode(
        {
            "vehicle": "Model Y",
            "algorithm": "移动平均",
            "horizon": 3,
            "from": "rolling",
            "digest": versions["baseline_digest"],
            "energy": "新能源汽车",
        }
    )
    tab.goto(url + "/web/#/forecast?" + params)
    expect(tab.locator(".version small")).to_contain_text(versions["extended"])
    assert [res.json()["version_key"] for res in seen] == ["baseline", "extended"]
    sign_in_at_prompt(tab, NAME, secret)
    expect(tab.locator("#algorithmSelect")).to_have_value("移动平均")
    expect(tab.locator("#historyChart .plot")).to_be_visible()
    assert versions["baseline_digest"] in tab.url and "from=rolling" in tab.url
    calls = []
    tab.on("request", lambda req: calls.append(urlsplit(req.url).path))
    tab.locator("#forecastBtn").click()
    expect(tab.get_by_text("比较时的数据版本或能源范围已改变", exact=False)).to_be_visible()
    assert "/api/forecast" not in calls
    print("PASS 版本与筛选项不一致时整组重读，登录后阻止跨版复用模型")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", default="chromium")
    expect.set_options(timeout=15000)
    errors = []
    with server(NAME) as (url, secret), sync_playwright() as p:
        browser = p.chromium.launch(channel=parser.parse_args().channel)

        def page():
            tab = browser.new_page(viewport={"width": 1440, "height": 900})
            tab.on("pageerror", lambda e: errors.append(str(e)))

            def record(res):
                path = urlsplit(res.url).path
                if res.status >= 400 and (path, res.status) not in {
                    (SAVE, 409),
                    ("/api/auth/me", 401),
                }:
                    errors.append((path, res.status))

            tab.on("response", record)
            return tab

        first = page()
        plans(first, page(), url, secret)
        roles(first, page(), url)
        snapshots(page(), url, secret)
        browser.close()
    assert not errors, errors


if __name__ == "__main__":
    main()
