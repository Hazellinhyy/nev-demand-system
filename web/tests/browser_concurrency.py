"""Exercise competing Vue actions on real, disposable API data with controlled response order."""

import argparse
import secrets
from urllib.parse import urlsplit

from browser_vue import (
    ADMIN,
    ANALYST,
    PUBLIC,
    VIEWER,
    account,
    btn,
    check_widths,
    downloaded,
    logout,
    menu,
    server,
    visit,
)
from playwright.sync_api import expect, sync_playwright

# Let the server finish a real request but pause its delivery to this page.
# This reproduces slow and out-of-order responses without replacing their payloads.
GATE = """
const realFetch = window.fetch.bind(window);
window.calls = [];
window.fetch = async (url, options) => {
  const path = new URL(url, location.href).pathname;
  window.calls.push(path);
  const held = window.hold === path;
  if (held) window.hold = null;
  const response = await realFetch(url, options);
  if (held) await new Promise(resolve => { window.resume = resolve });
  return response;
};
"""


def hold(tab, path):
    tab.evaluate("path => { window.hold = path; window.calls = [] }", path)


def release(tab):
    tab.wait_for_function("() => !!window.resume")
    tab.evaluate("""async () => {
      window.resume();
      window.resume = null;
      await new Promise(requestAnimationFrame);
      await new Promise(requestAnimationFrame);
    }""")


def count(tab, path):
    return tab.evaluate("path => window.calls.filter(p => p === path).length", path)


def task_controls(tab, baseline):
    """Use fixed task responses only, keeping every live collection endpoint out of reach."""
    base = "/api/update-center"
    prefix = "**/api/update-center/**"
    running = {"id": 71, "kind": "sweep", "state": "运行中", "label": "测试轮查"}
    stopped = dict(running, state="已停止", can_resume=True)
    parent = {
        "id": 72,
        "kind": "specs",
        "state": "失败",
        "label": "单车测试",
        "can_retry": True,
        "params": {"kind": "specs", "sid": "123", "limit": 8},
    }
    old = {
        "id": 73,
        "kind": "specs",
        "state": "失败",
        "label": "缺参任务",
        "params": None,
        "snapshot_link_status": "legacy_unknown",
    }
    child = dict(
        parent,
        id=74,
        parent_task_id=72,
        state="完成",
        can_retry=False,
        targets=["123"],
        completed=["123"],
        trigger_source="retry",
    )
    tasks = [running, parent, old, child]
    posted = []

    def dispatch(route):
        req = route.request
        path = req.url.split(base, 1)[-1]
        if req.method != "GET":
            assert req.method == "POST" and req.headers.get("authorization", "").startswith(
                "Bearer "
            )
            posted.append(path)
            if path == "/stop-sweep?task_id=71":
                tasks[0] = stopped
            route.fulfill(json={"id": 75, "message": "已接受测试命令"})
        elif path == "/summary":
            route.fulfill(json={**baseline, "runs": tasks, "busy": tasks[0]["state"] == "运行中"})
        elif path.startswith("/tasks/"):
            task = next(t for t in tasks if t["id"] == int(path.rsplit("/", 1)[-1]))
            flags = {"can_retry": "retry", "can_resume": "resume"}
            snapshots = (
                [{"id": i, "month": "2026-05", "row_count": i} for i in range(1, 13)]
                if task is child
                else []
            )
            route.fulfill(
                json={
                    "task": task,
                    "retry_attempts_logged": 2,
                    "retry_logs": [],
                    "retry_count": int(task is parent),
                    "related_snapshots": snapshots,
                    "related_spec_pages": [],
                    "supported_actions": [v for k, v in flags.items() if task.get(k)],
                }
            )
        else:
            route.continue_()

    def command(button, path):
        with tab.expect_response("**" + base + "/summary"):
            button.click()
        expect(tab.locator("#batchSpecsBtn")).to_be_enabled()
        assert posted.pop() == path

    tab.route(prefix, dispatch)
    try:
        btn(tab, "刷新状态").click()
        expect(tab.locator("#stopSweepBtn")).to_be_visible()
        expect(tab.locator("#nextBtn")).to_be_disabled()
        command(tab.locator("#stopSweepBtn"), "/stop-sweep?task_id=71")
        command(btn(tab, "续跑"), "/tasks/71/retry")
        dialog = tab.locator("dialog")
        tab.locator("tr", has_text="缺参任务").get_by_role("button", name="详情").click()
        expect(dialog).to_contain_text("历史记录未建立关联")
        expect(dialog.get_by_role("button", name="重试")).to_have_count(0)
        btn(tab, "关闭").click()
        tab.locator("tr", has_text="原任务 #72").get_by_role("button", name="详情").click()
        expect(dialog).to_contain_text("关联快照 #12")
        expect(dialog).to_contain_text("车系 123")
        btn(tab, "任务 #72").click()
        expect(dialog).to_contain_text("网页请求重试")
        command(dialog.get_by_role("button", name="重试"), "/tasks/72/retry")
        tab.locator("#carId").fill("123")
        command(tab.locator("#captureCarBtn"), "/run/specs?sid=123")
        command(tab.locator("#batchSpecsBtn"), "/run/specs?limit=15")
        command(tab.locator("#nextBtn"), "/run/next")
        command(tab.locator("#sweepBtn"), "/run/sweep")
        assert not posted
        print("PASS 固定任务响应下的停止、续跑、关联、重试、指定车系和批次参数")
    finally:
        tab.unroute(prefix, dispatch)


def registration_recovery(tab):
    tab.locator("#openAuthBtn").click()
    tab.locator("#registerTab").click()
    name = tab.locator("#authUsername")
    password = tab.locator("#authPassword")
    submit = tab.locator("#authSubmitBtn")
    error = tab.locator("dialog [role=alert]")
    name.fill("带空格 test")
    password.fill(secrets.token_urlsafe(18))
    submit.click()
    expect(error).to_contain_text("英文字母、数字或下划线")
    name.fill("race_admin")
    password.fill("短密码")
    submit.click()
    assert password.evaluate("input => input.validity.tooShort")
    assert count(tab, "/api/auth/register") == 0
    password.fill(secrets.token_urlsafe(18))
    with tab.expect_response("**/api/auth/register") as duplicate:
        submit.click()
    assert duplicate.value.status == 409
    expect(error).to_contain_text("返回登录")
    assert count(tab, "/api/auth/login") == 0
    tab.locator("#loginTab").click()
    expect(password).to_have_value("")
    expect(error).to_have_count(0)

    # 保留真实注册写入，模拟紧随其后的自动登录请求失败。
    tab.locator("#registerTab").click()
    username = "retry_" + secrets.token_hex(6)
    name.fill(username)
    password.fill(secrets.token_urlsafe(18))
    tab.route(
        "**/api/auth/login",
        lambda route: route.fulfill(status=401, json={"detail": "自动登录中断"}),
        times=1,
    )
    with tab.expect_response("**/api/auth/register") as created:
        submit.click()
    assert created.value.ok
    expect(error).to_contain_text("自动登录中断")
    expect(tab.locator("dialog [role=status]")).to_contain_text("注册成功")
    expect(submit).to_contain_text("立即登录")
    submit.click()
    expect(tab.locator(".identity b")).to_have_text(username)
    assert count(tab, "/api/auth/register") == 2
    assert count(tab, "/api/auth/login") == 2
    logout(tab)
    print("PASS 注册格式提示、同名冲突及自动登录中断后只重试登录")


def run(tab, url, admin):
    tab.add_init_script(GATE)
    tab.goto(url + "/")
    tab.locator("#kpiTotal").wait_for()
    registration_recovery(tab)
    account(tab, "race_admin", admin, register=False)
    # Enter the admin page directly. The summary already carries both versions.
    tab.goto(url + "/web/#/updates")
    tab.locator("#saveScheduleBtn").wait_for()
    expect(tab.locator("#publishedCutoff")).to_have_text("2026-10")
    assert count(tab, "/api/update-center/summary") == 1
    assert count(tab, "/api/versions") == 0
    assert count(tab, "/api/filters") == 1
    tab.locator("details", has_text="下载销量与核验明细").locator("summary").click()
    assert downloaded(tab, btn(tab, "销量修正记录")).stat().st_size > 100
    with tab.expect_download() as result:
        btn(tab, "JSON").click()
    assert result.value.path().stat().st_size > 100

    with tab.expect_response("**/api/update-center/summary") as summary:
        btn(tab, "刷新状态").click()
    task_controls(tab, summary.value.json())

    history_resume(tab)
    search_and_versions(tab)
    other = role_while_audit_pending(tab, url)
    rerun_and_leave(tab)
    cancelled_export(tab)
    session_switch(tab, url, other)


def history_resume(tab):
    # A historical resume must be linked to its original task instead of starting a new full run.
    prefix = "**/api/update-center/**"
    history_posts = []

    def resume_history(route):
        path = urlsplit(route.request.url).path
        if route.request.method != "GET":
            history_posts.append(path)
            route.fulfill(json={"id": 80, "message": "已接受续跑测试命令"})
        elif path.endswith("/history"):
            history = route.fetch()
            assert history.ok
            route.fulfill(json={**history.json(), "resume": True, "resume_task_id": 79})
        else:
            route.continue_()

    tab.route(prefix, resume_history)
    try:
        visit(tab, "history", "#openHistoryReportBtn")
        expect(tab.locator("#runHistoryBtn")).to_be_enabled()
        with tab.expect_response("**/api/update-center/summary"):
            btn(tab, "从断点继续核验").click()
        assert history_posts == ["/api/update-center/tasks/79/retry"]
        expect(tab.locator("#runHistoryBtn")).to_be_enabled()
    finally:
        tab.unroute(prefix, resume_history)
    btn(tab, "预览报告").click()
    with tab.expect_popup() as report:
        btn(tab, "新窗口打开").click()
    frame = report.value.locator("iframe")
    expect(frame).to_have_attribute("sandbox", "allow-scripts")
    expect(report.value.frame_locator("iframe").locator("#q")).to_be_visible()
    assert report.value.evaluate("window.opener === null")
    report.value.close()
    btn(tab, "关闭").click()
    assert downloaded(tab, btn(tab, "下载报告")).stat().st_size > 1000


def search_and_versions(tab):
    visit(tab, "analysis", "#monthlyChart .plot")
    # 总览与排行读到不同快照时，显示真实的 409，重试必须重新读取总览及其摘要。
    tab.route(
        "**/api/market/ranking?*",
        lambda route: route.continue_(
            headers={**route.request.headers, "x-nev-version": "baseline"}
        ),
        times=1,
    )
    tab.get_by_role("tab", name="车型销量").click()
    expect(tab.locator("main [role=alert]")).to_contain_text("市场数据已更新")
    expect(tab.locator("#exportCsvBtn")).to_be_disabled()
    with tab.expect_response("**/api/market/overview?*") as refreshed:
        btn(tab, "重试").click()
    assert refreshed.value.json()["meta"]["version_key"] == "extended"
    expect(tab.locator(".rank-bars")).to_be_visible()
    btn(tab, "表格").click()
    tab.locator("#topTable tr").first.wait_for()
    tab.get_by_label("搜索车型或厂商").fill("Model")
    hold(tab, "/api/market/ranking")
    btn(tab, "查询").click()
    tab.wait_for_function("() => !!window.resume")
    tab.get_by_label("搜索车型或厂商").fill("零跑C11")
    btn(tab, "查询").click()
    expect(tab.locator("#topTable")).to_contain_text("零跑C11")
    release(tab)
    # The late response for the earlier keyword must not overwrite the newer result.
    expect(tab.locator("#topTable")).not_to_contain_text("Model")
    assert count(tab, "/api/market/ranking") == 2

    # Hold a real filtered summary, change the energy constraint and reject the stale total.
    visit(tab, "", "#kpiTotal")
    hold(tab, "/api/market/overview")
    btn(tab, "近 12 个月").click()
    tab.wait_for_function("() => !!window.resume")
    with tab.expect_response("**/api/market/overview?*") as summary:
        tab.locator("#energyFilter").select_option("纯电动")
    current = summary.value.json()
    assert current["scope"]["energy_type"] == "纯电动" and current["scope"]["months"] == 12
    expected_total = f"{current['kpis']['total_sales']:,}"
    expect(tab.locator("#kpiTotal")).to_have_text(expected_total)
    release(tab)
    expect(tab.locator("#kpiTotal")).to_have_text(expected_total)
    expect(tab.locator("#energyBars .bar span")).to_have_text(["纯电动"])
    tab.locator("#resetFiltersBtn").click()
    expect(tab.locator("#kpiTotal")).to_be_visible()

    # Change version twice, letting the baseline filters arrive last.
    hold(tab, "/api/filters")
    tab.locator("#dataVersion").select_option("baseline")
    tab.wait_for_function("() => !!window.resume")
    with (
        tab.expect_response("**/api/filters") as active,
        tab.expect_response(
            lambda r: (
                "/api/market/overview?" in r.url
                and r.request.headers.get("x-nev-version") == "extended"
            )
        ) as summary,
    ):
        tab.locator("#dataVersion").select_option("extended")
    assert active.value.request.headers["x-nev-version"] == "extended"
    payload = summary.value.json()
    assert payload["meta"]["version_key"] == "extended"
    expect(tab.locator("#kpiTotal")).to_have_text(f"{payload['kpis']['total_sales']:,}")
    expect(tab.locator(".version small")).to_have_text("2026-10")
    release(tab)
    expect(tab.locator(".version small")).to_have_text("2026-10")
    assert (
        tab.locator("#energyFilter option").all_text_contents()
        == active.value.json()["energy_types"]
    )
    visit(tab, "forecast", "#vehicleInput")
    tab.evaluate("location.hash = '/forecast?vehicle=零跑C11'")
    expect(tab.locator("#vehicleInput")).to_have_value("零跑C11")
    print("PASS 任务汇总复用、重复查询、迟到的车系结果与路由车型切换")


def role_while_audit_pending(tab, url):
    # Create a second real account without changing this page's current session.
    other = {"username": "race_viewer", "password": secrets.token_urlsafe(18)}
    assert tab.request.post(url + "/api/auth/register", data=other).ok
    hold(tab, "/api/admin/audit-logs")
    visit(tab, "users", "tbody tr")
    tab.locator("#auditTab").click()
    tab.wait_for_function("() => !!window.resume")
    tab.locator("#usersTab").click()
    role = tab.get_by_label("race_viewer 的角色")
    expect(role).to_have_value("viewer")
    role.select_option("analyst")
    release(tab)
    expect(role).to_have_value("analyst")

    return other


def rerun_and_leave(tab):
    visit(tab, "research", "form.panel")
    btn(tab, "运行预览").click()
    expect(btn(tab, "保存实验")).to_be_enabled(timeout=60000)
    with tab.expect_response("**/api/research/rolling") as saved:
        btn(tab, "保存实验").click()
    rid = saved.value.json()["id"]
    assert rid
    visit(tab, "reports", "button.title")
    btn(tab, "详情").click()
    hold(tab, f"/api/forecast-runs/{rid}/rerun")
    btn(tab, "按原输入重跑").click()
    tab.wait_for_function("() => !!window.resume")
    btn(tab, "关闭").click()
    with tab.expect_response("**/api/data-quality") as quality:
        visit(tab, "quality", "#qualityGrid")
    release(tab)
    tab.wait_for_load_state("networkidle")
    expect(tab.locator("#qualityGrid")).to_be_visible()
    assert count(tab, "/api/forecast-runs") == 0
    stale_quality_page(tab)
    quality_display(tab, quality.value.json())


def stale_quality_page(tab):
    # 用另一个真实发布版本处理下一页查询，复现摘要和明细跨版本的冲突。
    endpoint = "**/api/data-quality/issues?*"
    tab.locator("#issueRecords").click()
    expect(tab.locator("#issueRows > tr")).to_have_count(20)

    def other_version(route):
        route.continue_(headers={**route.request.headers, "x-nev-version": "baseline"})

    tab.route(endpoint, other_version, times=1)
    with (
        tab.expect_response("**/api/data-quality") as summary,
        tab.expect_response(endpoint) as conflict,
    ):
        btn(tab, "下一页").click()
    assert conflict.value.status == 409
    assert summary.value.ok and summary.value.json()["provenance"]["active_version"] == "extended"
    expect(tab.locator("#issueRows")).to_have_count(0)
    expect(tab.locator("main")).to_contain_text("数据版本已变化")
    with tab.expect_response(endpoint) as result:
        tab.locator("#issueRecords").click()
    assert (
        result.value.json()["page"] == 1
        and result.value.json()["version_digest"]
        == summary.value.json()["provenance"]["version_digest"]
    )
    expect(tab.locator("#issueRows > tr")).to_have_count(20)
    tab.keyboard.press("Escape")
    print("PASS 明细摘要冲突后自动重读并从第一页核对")


def incompatible_quality_summary(tab, payload):
    def old_summary(route):
        route.fulfill(status=200, json=payload)

    tab.route("**/api/data-quality", old_summary, times=1)
    btn(tab, "重新读取").click()
    alert = tab.locator("main [role=alert]")
    expect(alert).to_contain_text("重启本机服务")
    expect(tab.locator("#qualityGrid")).to_have_count(0)
    alert.get_by_role("button", name="重试").click()
    expect(tab.locator("#qualityGrid")).to_contain_text("48,161 / 71,717")
    expect(alert).to_have_count(0)


def quality_display(tab, payload):
    diff = payload["version_diff"]
    expect(tab.locator("#historyScope,#versionDifference,#liveValidation")).to_have_count(0)
    tab.locator("#sourceScope summary").click()
    expect(tab.locator("main")).not_to_contain_text(diff["historical_scope"])
    expect(tab.locator("main")).not_to_contain_text(payload["provenance"]["version_digest"])
    endpoint = "**/api/admin/data-versions"
    with tab.expect_response(endpoint) as admin_response:
        visit(tab, "versions", "#versionTable")
    management = admin_response.value.json()
    proof = tab.get_by_text(payload["provenance"]["version_digest"], exact=True)
    expect(proof).to_have_count(1)
    expect(proof).not_to_be_visible()
    tab.locator(".version-proof summary").last.click()
    expect(proof).to_be_visible()
    for title, field in (("内容修订", "revised_rows"), ("仅排名变化", "rank_changed_rows")):
        value = tab.locator("#versionDifference dl div").filter(has_text=title).locator("dd")
        expect(value).to_have_text(f"{diff[field]:,} 条")
    visit(tab, "governance", "#historyScope")
    expect(tab.locator("#historyScope")).to_contain_text(diff["historical_scope"])
    expect(tab.locator(".batch").first).to_contain_text(f"{diff['may_2026_reconciled_rows']} 条")
    expect(tab.locator(".batch").first).to_contain_text(f"{diff['may_2026_reconciled_cells']} 格")

    def no_validation(route):
        route.fulfill(
            json={
                **management,
                "governance": [],
                "version_diff": {**diff, "historical_scope": "当前数据不适用原有治理记录。"},
                "live_validation": {
                    **management["live_validation"],
                    "pass_rate": None,
                    "active_spec_count": 0,
                    "issue_spec_count": 0,
                    "evaluated_spec_count": 0,
                },
            }
        )

    tab.route(endpoint, no_validation, times=2)
    visit(tab, "versions", "#liveValidation")
    expect(tab.locator("#liveValidation")).to_contain_text("未评估")
    visit(tab, "governance", "#historyScope")
    expect(tab.locator("#historyScope")).to_contain_text("不适用")
    visit(tab, "quality", "#qualityGrid")
    hold(tab, "/api/data-quality")
    tab.locator("#dataVersion").select_option("baseline")
    tab.wait_for_function("() => !!window.resume")
    tab.locator("#dataVersion").select_option("extended")
    expect(tab.locator("#qualityGrid")).to_contain_text("48,161 / 71,717")
    release(tab)
    tab.wait_for_load_state("networkidle")
    expect(tab.locator("#qualityGrid")).to_contain_text("48,161 / 71,717")

    for missing in ({"coverage", "field_quality", "usability", "continuity"}, {"usability"}):
        incompatible_quality_summary(tab, {k: v for k, v in payload.items() if k not in missing})
    print("PASS 旧服务返回不完整质量摘要时提示重启，重试可恢复真实数据")

    def empty_quality(route):
        coverage = {k: 0 for k in payload["coverage"] if k.endswith("_rows")}
        fields = {k: 0 for k in payload["field_quality"] if k.endswith(("_cells", "_rows"))}
        route.fulfill(
            json={
                **payload,
                "spec_validation_pass_rate": None,
                "sales_rows": 0,
                "energy_matched_rows": 0,
                "energy_match_rate": None,
                "completeness_rate": None,
                "sales_start": None,
                "sales_end": None,
                "sales_months": 0,
                "continuity": {"rate": None, "observed_months": 0, "expected_months": 0},
                "usability": {key: 0 for key in payload["usability"]},
                "anomalies": [],
                "raw_fields": None,
                "coverage": {
                    **coverage,
                    "total_sales": 0,
                    "matched_sales": 0,
                    "missing_cells": 0,
                    "total_cells": 0,
                    "weighted_rate": None,
                    "missing_rate": None,
                    "monthly": [],
                    "top_vehicles": [],
                    "match_rate": None,
                    "missing_months": [],
                    "reasons": [],
                },
                "live_validation": {
                    **payload["live_validation"],
                    "pass_rate": None,
                    "active_spec_count": 0,
                    "issue_spec_count": 0,
                    "evaluated_spec_count": 0,
                },
                "field_quality": {**fields, "completeness_rate": None, "missing_by_field": {}},
                "history": {"applicable": False, "may_checked_rows": None},
                "provenance": {**payload["provenance"], "active_version": "baseline"},
                "version_diff": {
                    **diff,
                    "historical_scope": "当前数据不适用原有治理记录。",
                    "may_2026_reconciled_rows": None,
                    "may_2026_reconciled_cells": None,
                    "history_53_groups_reconciled": None,
                    "high_45_outliers_reconciled": None,
                },
            }
        )

    tab.route("**/api/data-quality", empty_quality, times=1)
    tab.locator("#dataVersion").select_option("baseline")
    expect(tab.locator("#qualityGrid b")).to_have_text(
        ["0", "未评估", "未评估", "未评估", "未评估", "0"]
    )
    expect(tab.locator("#historyScope,#liveValidation,#usability")).to_have_count(0)
    tab.locator("#sourceScope summary").click()
    expect(tab.locator("#sourceScope")).to_contain_text(f"{payload['spec_rows']:,} 款")
    expect(tab.locator("main")).not_to_contain_text("NaN")
    print("PASS 真实质量摘要、迟到响应、固定缺样本响应下的空值与不适用显示")


def cancelled_export(tab):
    visit(tab, "reports", "button.title")
    first = tab.locator("button.title").first
    first.click()
    tab.locator("dialog .facts.conditions").wait_for()
    current_id = tab.evaluate("new URLSearchParams(location.hash.split('?')[1]).get('id')")
    events = []

    def record_download(event):
        events.append(event.suggested_filename)

    tab.on("download", record_download)
    hold(tab, f"/api/forecast-runs/{current_id}/report.md")
    btn(tab, "Markdown").click()
    tab.wait_for_function("() => !!window.resume")
    btn(tab, "关闭").click()
    visit(tab, "datasets", "#datasetFile")
    release(tab)
    tab.wait_for_load_state("networkidle")
    tab.remove_listener("download", record_download)
    assert not events, events
    print("PASS 离页后不下载上一个报告")


def session_switch(tab, url, other):
    # Another tab logs into a distinct account while the old logout is in flight.
    other_page = tab.context.new_page()
    other_page.goto(url + "/")
    other_page.locator("#logoutBtn").wait_for()
    tab.bring_to_front()
    hold(tab, "/api/auth/logout")
    tab.locator("#logoutBtn").click()
    tab.wait_for_function("() => !!window.resume")
    result = other_page.request.post(url + "/api/auth/login", data=other)
    assert result.ok
    token = result.json()["token"]
    other_page.evaluate("t => localStorage.setItem('nev_auth_token', t)", token)
    expect(tab.locator(".identity b")).to_have_text(other["username"])
    release(tab)
    expect(tab.locator(".identity b")).to_have_text(other["username"])
    assert tab.evaluate("localStorage.getItem('nev_auth_token')") == token
    menu(tab, VIEWER)
    other_page.close()
    visit(tab, "reports", "main h2 .tag")
    tab.wait_for_load_state("networkidle")
    # A second client expires the session on the server only.
    revoke = tab.request.post(
        url + "/api/auth/logout", headers={"Authorization": "Bearer " + token}
    )
    assert revoke.ok
    with tab.expect_response("**/api/forecast-runs?*") as expired:
        btn(tab, "筛选").click()
    assert expired.value.status == 401
    expect(tab.locator("#authSubmitBtn")).to_be_visible()
    assert tab.evaluate("localStorage.getItem('nev_auth_token')") is None
    expect(tab.locator("#kpiTotal")).to_be_visible()
    print("PASS 会话到期清理登录信息并返回市场首页")
    print("PASS 审计加载不覆盖角色编辑、离页重跑不抢回焦点、跨标签注销不清除新会话")


def create_account(tab, name, initial):
    visit(tab, "users", "#userSummary")
    counters = tab.locator("#userSummary b")
    before = [int(n) for n in counters.all_text_contents()]
    tab.locator("#createUserBtn").click()
    tab.locator("#createUsername").fill(name)
    tab.locator("#createRole").select_option("analyst")
    tab.locator("#createPassword").fill(initial)
    check_widths(tab, "创建用户")
    tab.set_viewport_size({"width": 390, "height": 900})
    btn(tab, "取消").click(trial=True)
    with tab.expect_response("**/api/admin/users") as created:
        tab.locator("#submitUser").click()
    result = created.value.json()
    assert created.value.ok and result["must_change_password"] and result["role"] == "analyst"
    assert result["username"] == name and result["last_login_at"] is None
    assert initial not in created.value.text()
    expect(counters).to_have_text(
        [str(before[0] + 1), str(before[1] + 1), str(before[2]), str(before[3])]
    )
    expect(tab.locator(".identity b")).to_have_text("race_admin")
    tab.locator("#userFilter").fill(name)
    tab.locator("#roleFilter").select_option("analyst")
    tab.locator("#statusFilter").select_option("true")
    rows = tab.locator("#userRows tr")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text(name)
    expect(rows).to_contain_text("待改密")
    expect(rows).to_contain_text("暂无记录")
    check_widths(tab, "用户管理长用户名")
    return result["id"]


def sign_in_at_prompt(tab, name, password):
    tab.locator("#authUsername").fill(name)
    tab.locator("#authPassword").fill(password)
    with tab.expect_response("**/api/auth/login") as signed:
        tab.locator("#authSubmitBtn").click()
    assert signed.value.ok
    expect(tab.locator(".identity b")).to_have_text(name)


def first_login(tab, url, name, initial, password):
    tab.goto(url + "/web/#/forecast?vehicle=Model%20Y&horizon=3")
    expect(tab.locator("#authSubmitBtn")).to_be_visible()
    check_widths(tab, "受限入口登录")
    sign_in_at_prompt(tab, name, initial)
    expect(tab.locator("dialog")).to_contain_text("修改初始密码")
    menu(tab, PUBLIC)
    expect(tab.locator("#vehicleInput")).to_have_count(0)
    tab.locator("#currentPassword").fill(initial)
    tab.locator("#newPassword").fill(password)
    tab.locator("#confirmPassword").fill(password)
    check_widths(tab, "首次登录改密")
    tab.set_viewport_size({"width": 390, "height": 900})
    btn(tab, "取消").click(trial=True)
    with tab.expect_response("**/api/auth/change-password") as changed:
        tab.locator("#changePasswordSubmit").click()
    assert changed.value.ok and changed.value.json()["logged_out"]
    expect(tab.locator("dialog")).to_contain_text("请用新密码重新登录")
    assert tab.evaluate("localStorage.getItem('nev_auth_token')") is None
    sign_in_at_prompt(tab, name, password)
    expect(tab.locator("#vehicleInput")).to_have_value("Model Y")
    expect(tab.locator("#horizonSelect")).to_have_value("3")
    expect(tab.locator("#historyChart .plot")).to_be_visible()
    menu(tab, ANALYST)
    check_widths(tab, "重新登录后恢复车系与角色")
    print("PASS 两个独立浏览器环境，管理员创建账号、首登改密与受限目标恢复")


def change_access(tab, target, name, uid):
    # A confirmation that was cancelled must not update the account or the audit log.
    tab.locator("#roleFilter").select_option("")
    tab.locator("#statusFilter").select_option("")
    row = tab.locator("#userRows tr", has_text=name)
    expect(row.locator("time")).to_have_count(2)
    expect(row).not_to_contain_text("待改密")
    role = tab.get_by_label(name + " 的角色")
    role.select_option("viewer")
    prompts = []

    def confirm(dialog):
        prompts.append(dialog.message)
        if len(prompts) == 1:
            dialog.dismiss()
        else:
            dialog.accept()

    tab.on("dialog", confirm)
    btn(row, "保存角色").click()
    expect(btn(row, "保存角色")).to_be_enabled()

    def change(action, field, value):
        with tab.expect_response(f"**/api/admin/users/{uid}") as response:
            btn(row, action).click()
        assert response.value.ok and response.value.json()[field] == value
        expect(btn(row, "详情")).to_be_enabled()

    change("保存角色", "role", "viewer")
    assert prompts[0] == prompts[1] and name in prompts[0] and "分析员 → 普通用户" in prompts[0]
    expect(role).to_have_value("viewer")
    with target.expect_response("**/api/forecast?*") as forbidden:
        target.locator("#forecastBtn").click()
    assert forbidden.value.status == 403
    expect(target.locator(".identity small")).to_have_text("普通用户")
    expect(target.locator("#kpiTotal")).to_be_visible()
    expect(target.locator("#vehicleInput")).to_have_count(0)
    menu(target, VIEWER)
    target.reload()
    visit(target, "reports", "main h2 .tag")
    change("停用", "is_active", False)
    expect(btn(row, "启用")).to_be_visible()
    with target.expect_response("**/api/forecast-runs?*") as expired:
        btn(target, "筛选").click()
    assert expired.value.status == 401
    expect(target.locator("#authSubmitBtn")).to_be_visible()
    expect(target.locator("#kpiTotal")).to_be_visible()
    menu(target, PUBLIC)
    change("启用", "is_active", True)
    expect(btn(row, "停用")).to_be_visible()
    expect(target.locator("#authSubmitBtn")).to_be_visible()
    assert len(prompts) == 4 and all(name in message for message in prompts)
    print("PASS 取消编辑、降级、会话失效与恢复后仍需登录")


def check_audits(tab, name):
    btn(tab.locator("#userRows tr", has_text=name), "详情").click()
    recent = tab.locator("#recentAuditRows")
    for label in ("创建用户", "本人修改密码", "修改角色", "停用账号", "恢复账号"):
        expect(recent).to_contain_text(label)
    check_widths(tab, "用户详情及近期审计")
    btn(tab, "关闭").click()
    tab.locator("#auditTab").click()
    tab.locator("#auditActor").fill("race_admin")
    tab.locator("#auditTarget").fill(name)
    tab.locator("#auditAction").select_option("user.role")
    tab.locator("#auditResult").select_option("success")
    matches = tab.locator("#auditRows tr")
    expect(matches).to_have_count(1)
    expect(matches).to_contain_text("角色由分析员改为普通用户")
    expect(matches.locator("td").nth(1)).to_have_text("race_admin")
    expect(matches.locator("td").nth(3)).to_contain_text(name)
    check_widths(tab, "审计筛选")
    print("PASS 详情按目标显示近期记录，审计按操作者、目标、事件及结果查询")


def account_lifecycle(browser, url, admin):
    operator = browser.new_context()
    member = browser.new_context()
    tab = operator.new_page()
    target = member.new_page()
    errors = []
    for page in (tab, target):
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on(
            "response",
            lambda r: errors.append((r.status, urlsplit(r.url).path)) if r.status >= 400 else None,
        )
        page.on(
            "console",
            lambda msg: (
                errors.append(msg.text)
                if msg.type == "error"
                and not any(
                    status in msg.text for status in ("401 (Unauthorized)", "403 (Forbidden)")
                )
                else None
            ),
        )
    name = "managed_" + secrets.token_hex(8)
    initial, password = secrets.token_urlsafe(18), secrets.token_urlsafe(18)
    try:
        tab.goto(url + "/")
        account(tab, "race_admin", admin, register=False)
        menu(tab, ADMIN)
        uid = create_account(tab, name, initial)
        first_login(target, url, name, initial, password)
        change_access(tab, target, name, uid)
        check_audits(tab, name)
        target.locator("#continueGuest").click()
        target.goto(url + "/web/#/users")
        sign_in_at_prompt(target, name, password)
        expect(target.locator(".toast.error")).to_contain_text("需要管理员权限")
        expect(target.locator("#userRows")).to_have_count(0)
        menu(target, VIEWER)
        target.reload()
        visit(target, "reports", "main h2 .tag")
        visit(target, "quality", "#qualityGrid")
        visit(target, "reports", "main h2 .tag")
        logout(target)
        target.go_back()
        expect(target.locator("#qualityGrid")).to_be_visible()
        target.go_back()
        expect(target.locator("#authSubmitBtn")).to_be_visible()
        expect(target.locator("main h2 .tag,button.title,#userRows")).to_have_count(0)
        menu(target, PUBLIC)
        assert errors == [(403, "/api/forecast"), (401, "/api/forecast-runs")], errors
        print("PASS 权限不足提示、退出后后退不显示原有私有内容，四种屏宽均可操作")
    finally:
        member.close()
        operator.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=["chrome", "msedge", "chromium"], default="chrome")
    args = parser.parse_args()
    with server("race_admin") as (url, admin), sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel, headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        tab = context.new_page()
        tab.set_default_timeout(60000)
        expect.set_options(timeout=15000)
        errors = []
        tab.on("pageerror", lambda error: errors.append(str(error)))
        tab.on(
            "console",
            lambda m: (
                errors.append(m.text)
                if m.type == "error"
                and "401 (Unauthorized)" not in m.text
                and "409 (Conflict)" not in m.text
                else None
            ),
        )
        tab.on("dialog", lambda dialog: dialog.accept())
        tab.on(
            "response",
            lambda r: errors.append((r.status, urlsplit(r.url).path)) if r.status >= 400 else None,
        )
        run(tab, url, admin)
        assert errors == [
            (409, "/api/auth/register"),
            (401, "/api/auth/login"),
            (409, "/api/market/ranking"),
            (409, "/api/data-quality/issues"),
            (401, "/api/forecast-runs"),
        ], errors
        context.close()
        account_lifecycle(browser, url, admin)
        browser.close()


if __name__ == "__main__":
    main()
