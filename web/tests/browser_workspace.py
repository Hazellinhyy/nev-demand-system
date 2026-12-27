"""跨终端权限、计划并发、错版响应和受限入口。使用真实临时服务和独立会话。"""

import argparse
import secrets
from urllib.parse import parse_qs, urlencode, urlsplit

from browser_concurrency import GATE, count, hold, release, sign_in_at_prompt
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


def archives(admin, second, uploads, errors):
    visit(admin, "datasets", "#datasetFile")
    for tab in (admin, second):
        tab.on("dialog", lambda dialog: dialog.accept())
    file = {
        "name": "抽样边界.csv",
        "mimeType": "text/csv",
        "buffer": b"month\n" + b"2025-01\n" * 100_000 + b"2025-02\n",
    }
    admin.locator("#datasetFile").set_input_files(file)
    upload = "/api/datasets/upload"
    result = response(admin, upload, btn(admin, "上传并校验").click, auth=True).json()
    detail = f"/api/datasets/{result['id']}"
    review = f"/api/admin/datasets/{result['id']}/review"
    assert result["row_count"] == 100_001
    expect(admin.get_by_text("样本时间范围", exact=True)).to_be_visible()
    expect(admin.locator("dialog")).to_contain_text("2025-01 ~ 2025-01")
    visit(second, "datasets", "#datasetFile")
    btn(second, "详情与审核").click()
    expect(second.locator("dialog .tag").first).to_have_text("待审核")

    def conflict(method, path, action, reason):
        with second.expect_response(
            lambda r: r.request.method == method and urlsplit(r.url).path == path
        ) as failed:
            btn(second, action).click()
        assert failed.value.status == 409
        errors.remove((second, method, path, 409))
        expect(second.locator("#archiveConflict")).to_contain_text(reason)
        return failed.value.request

    first = response(admin, review, btn(admin, "通过审核").click, auth=True)
    initial = first.request.post_data_json
    assert isinstance(initial, dict) and initial["expected_reviewed_at"] is None
    stale = conflict("DELETE", detail, "删除归档", "已由其他管理员审核")
    assert urlsplit(stale.url).query == "expected_reviewed_at="
    expect(second.locator("dialog .tag").first).to_have_text("已审核通过")
    changed = response(admin, review, btn(admin, "驳回").click, auth=True)
    stale = conflict("PATCH", review, "驳回", "已由其他管理员审核")
    current = changed.request.post_data_json
    outdated = stale.post_data_json
    assert isinstance(current, dict) and isinstance(outdated, dict)
    previous = current["expected_reviewed_at"]
    assert previous and outdated["expected_reviewed_at"] == previous
    expect(second.locator("dialog .tag").first).to_have_text("审核未通过")
    check_widths(second, "归档并发审核")

    # 仅改动临时服务本次上传的文件，验证当前摘要与登记值不一致时前后端一致阻止通过。
    (stored,) = uploads.glob("*.csv")
    assert stored.read_bytes() == file["buffer"]
    stored.write_bytes(file["buffer"].replace(b"2025-02", b"2025-03"))
    stale = conflict("PATCH", review, "通过审核", "登记摘要不符")
    expect(second.locator("dialog")).to_contain_text("文件校验失败")
    expect(btn(second, "通过审核")).to_be_disabled()
    second.locator("dialog summary").click()
    expect(second.locator("dialog details")).to_contain_text("SHA256 登记值")
    expect(second.locator("dialog code")).to_have_text(result["sha256"])
    check_widths(second, "归档核验失败")
    removed = response(second, detail, btn(second, "删除归档").click, auth=True)
    assert parse_qs(urlsplit(removed.url).query)["expected_reviewed_at"] == [
        stale.post_data_json["expected_reviewed_at"]
    ]
    assert removed.json() == {"deleted": result["id"], "cleanup_pending": False}
    expect(second.locator("main")).to_contain_text(f"已删除归档 #{result['id']}")
    assert not stored.exists()

    # 服务器已接收，离页后返回的上传结果不应拉取归档详情或重新打开窗口。
    second.evaluate("() => {" + GATE + "}")
    hold(second, upload)
    second.locator("#datasetFile").set_input_files({**file, "buffer": b"month\n2025-01\n"})
    delayed = response(second, upload, btn(second, "上传并校验").click, auth=True)
    second.wait_for_function("() => !!window.resume")
    visit(second, "updates", "#saveScheduleBtn")
    release(second)
    late = delayed.json()
    assert count(second, f"/api/datasets/{late['id']}") == count(second, "/api/datasets") == 0
    expect(second.locator("dialog")).to_have_count(0)
    print("PASS 归档样本口径、跨终端审核和删除冲突、摘要异常、离页响应及四屏布局")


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

    def prepare(root, env):
        nonlocal uploads
        uploads = root / "uploads"

    uploads = None
    with server(NAME, prepare=prepare) as (url, secret), sync_playwright() as p:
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
                    errors.append((tab, res.request.method, path, res.status))

            tab.on("response", record)
            return tab

        first, second = page(), page()
        plans(first, second, url, secret)
        archives(first, second, uploads, errors)
        roles(first, page(), url)
        snapshots(page(), url, secret)
        browser.close()
    assert not errors, errors


if __name__ == "__main__":
    main()
