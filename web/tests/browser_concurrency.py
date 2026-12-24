"""Exercise competing Vue actions on real, disposable API data with controlled response order."""

import argparse
import secrets
from urllib.parse import urlsplit

from browser_vue import VIEWER, account, btn, downloaded, menu, server, visit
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
            if path == "/stop-sweep":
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
        command(tab.locator("#stopSweepBtn"), "/stop-sweep")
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


def run(tab, url):
    tab.add_init_script(GATE)
    tab.goto(url + "/")
    tab.locator("#kpiTotal").wait_for()
    account(tab, "race_admin", secrets.token_urlsafe(18))
    # Enter the admin page directly. The summary already carries both versions.
    tab.goto(url + "/web/#/updates")
    tab.locator("#saveScheduleBtn").wait_for()
    expect(tab.locator(".version small")).to_have_text("2026-10")
    assert count(tab, "/api/update-center/summary") == 1
    assert count(tab, "/api/versions") == 0
    assert count(tab, "/api/filters") == 1
    tab.locator("details", has_text="下载销量与核验明细").locator("summary").click()
    assert downloaded(tab, btn(tab, "5 月 · 固化核验")).stat().st_size > 100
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
    visit(tab, "analysis", "#topTable tr")
    tab.get_by_label("查找车系").fill("Model")
    hold(tab, "/api/vehicles")
    btn(tab, "检索").click()
    tab.wait_for_function("() => !!window.resume")
    btn(tab, "检索").click()
    assert count(tab, "/api/vehicles") == 1
    tab.get_by_label("查找车系").fill("零跑C11")
    btn(tab, "检索").click()
    table = tab.locator("section", has=tab.get_by_label("查找车系")).locator("tbody")
    expect(table).to_contain_text("零跑C11")
    release(tab)
    expect(table).not_to_contain_text("Model")
    assert count(tab, "/api/vehicles") == 2

    # Change version twice, letting the baseline filters arrive last.
    hold(tab, "/api/filters")
    tab.locator("#dataVersion").select_option("baseline")
    tab.wait_for_function("() => !!window.resume")
    with tab.expect_response("**/api/filters") as active:
        tab.locator("#dataVersion").select_option("extended")
    assert active.value.request.headers["x-nev-version"] == "extended"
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
    tab.wait_for_function("() => !!window.resume")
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
    quality_display(tab, quality.value.json())


def quality_display(tab, payload):
    diff = payload["version_diff"]
    expect(tab.locator("main")).to_contain_text(diff["historical_scope"])
    expect(tab.locator("main")).to_contain_text(payload["provenance"]["version_digest"])
    expect(tab.locator("main")).to_contain_text(
        f"内容修订 {diff['revised_rows']} 行，仅排名变化 {diff['rank_changed_rows']} 行"
    )
    expect(tab.locator("main")).to_contain_text(
        f"{diff['may_2026_reconciled_rows']} 行 · {diff['may_2026_reconciled_cells']} 格"
    )

    def empty_quality(route):
        route.fulfill(
            json={
                **payload,
                "spec_validation_pass_rate": None,
                "sales_rows": 0,
                "energy_match_rate": None,
                "completeness_rate": None,
                "sales_start": None,
                "sales_end": None,
                "sales_months": 0,
                "version_diff": {
                    **diff,
                    "historical_scope": "当前工作簿不适用教师原件的固定核验清单。",
                    "may_2026_reconciled_rows": None,
                    "may_2026_reconciled_cells": None,
                    "history_53_groups_reconciled": None,
                    "high_45_outliers_reconciled": None,
                },
            }
        )

    tab.route("**/api/data-quality", empty_quality, times=1)
    tab.locator("#dataVersion").select_option("baseline")
    expect(tab.locator("main")).to_contain_text("未评估")
    expect(tab.locator("main")).to_contain_text("— 行 · — 格")
    expect(tab.locator("#qualityGrid b")).to_have_text(["0", f"{payload['spec_rows']:,}", "—", "—"])
    print("PASS 真实质量摘要及固定缺样本响应下的空值显示")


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=["chrome", "msedge", "chromium"], default="chrome")
    args = parser.parse_args()
    with server() as url, sync_playwright() as playwright:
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
                if m.type == "error" and "401 (Unauthorized)" not in m.text
                else None
            ),
        )
        tab.on("dialog", lambda dialog: dialog.accept())
        tab.on(
            "response",
            lambda r: errors.append((r.status, urlsplit(r.url).path)) if r.status >= 400 else None,
        )
        run(tab, url)
        assert errors == [(401, "/api/forecast-runs")], errors
        browser.close()


if __name__ == "__main__":
    main()
