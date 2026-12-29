"""Audit the compiled UI with the local axe-core package and an isolated admin DB."""

import argparse
from pathlib import Path

from browser_vue import ADMIN, account, btn, server, visit
from playwright.sync_api import Page, expect, sync_playwright

AXE = Path(__file__).resolve().parents[1] / "node_modules/axe-core/axe.min.js"
TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]
PAGES = {
    "": "#kpiTotal",
    "analysis": "#monthlyChart .plot",
    "quality": "#qualityGrid",
    "forecast": "#historyChart .plot",
    "compare": "#compareBtn",
    "reports": "main h2",
    "research": "form.panel",
    "datasets": "tbody tr",
    "updates": "#carBtn",
    "history": "#openHistoryReportBtn",
    "users": "tbody tr",
    "versions": "#versionTable",
    "governance": "#historyScope .batch",
    "vehicle": "#vehicleProfile",
}


def audit(tab: Page, state: str, width: int) -> int:
    tab.set_viewport_size({"width": width, "height": 900})
    # Wait for responsive chart layout and fonts before measuring contrast and hit targets.
    violations = tab.evaluate(
        """async tags => {
            await document.fonts.ready
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
            const { violations } = await axe.run(document, {
                runOnly: { type: 'tag', values: tags },
                resultTypes: ['violations']
            })
            return violations.map(({id, nodes}) => ({
                rule: id, count: nodes.length, target: nodes[0].target.join(' '),
                issue: nodes[0].failureSummary
            }))
        }""",
        TAGS,
    )
    count = sum(item["count"] for item in violations)
    print("FAIL" if count else "PASS", f"/{state} {width}px")
    for item in violations:
        print(
            f"  {item['rule']} × {item['count']} · {item['target']}",
            " ".join(item["issue"].split()),
        )
    return count


def audit_both(tab: Page, state: str) -> int:
    count = sum(audit(tab, state, width) for width in (1440, 390))
    tab.set_viewport_size({"width": 1440, "height": 900})
    return count


def run(tab: Page, url: str, password: str):
    assert set(PAGES) == ADMIN | {"vehicle"}
    tab.goto(url + "/web/")
    tab.locator("#kpiTotal").wait_for()
    tab.add_script_tag(path=AXE)
    print("axe-core", tab.evaluate("axe.version"), *TAGS)
    tab.locator("#openAuthBtn").click()
    count = audit_both(tab, " 登录框")
    tab.locator("#continueGuest").click()
    account(tab, "access_admin", password, register=False)
    expect(tab.locator("#switchWorkspace")).to_be_visible()
    expect(tab.locator(".toast")).to_have_count(0)
    for route, ready in PAGES.items():
        if route == "vehicle":
            tab.goto(url + "/web/#/vehicle?vehicle=Model%20Y")
            tab.locator(ready).wait_for()
        else:
            visit(tab, route, ready)
        if route == "compare":
            expect(tab.locator(ready)).to_be_enabled()
        expect(tab.locator(".placeholder .spinner")).to_have_count(0)
        expect(tab.locator("main .error, .toast.error")).to_have_count(0)
        count += audit_both(tab, route)
        if route == "":
            tab.locator("#askMarket").click()
            tab.locator("#askInput").wait_for()
            count += audit_both(tab, " 车市助手")
            tab.keyboard.press("Escape")
            tab.locator("#dataFreshness").click()
            tab.locator("#chargingHistory tbody tr").first.wait_for()
            count += audit_both(tab, " 数据时效")
            tab.keyboard.press("Escape")
            tab.locator(".rail a.router-link-active").focus()
            tab.set_viewport_size({"width": 390, "height": 900})
            toggle = btn(tab, "打开导航")
            expect(toggle).to_be_focused()
            toggle.click()
            expect(btn(tab, "关闭导航")).to_be_focused()
            count += audit(tab, " 导航抽屉", 390)
            tab.keyboard.press("Escape")
            tab.locator("#scopeVehicle").fill("Model")
            tab.locator("#scopeVehicleOptions [role=option]").first.wait_for()
            count += audit_both(tab, " 车型候选")
            tab.keyboard.press("Escape")
            tab.locator("#marketData summary").click()
            count += audit_both(tab, " 数据概况")
        elif route == "analysis":
            btn(tab, "表格").click()
            tab.locator("#monthlyTable").wait_for()
            count += audit_both(tab, "analysis 月度表格")
            tab.get_by_role("tab", name="车型销量").click()
            tab.locator("#topTable").wait_for()
            count += audit_both(tab, "analysis 车型排行")
        elif route == "forecast":
            tab.locator("#openContextStudy").click()
            tab.locator("#contextStudy .spinner").wait_for(state="hidden")
            count += audit_both(tab, " 多因素检验")
            tab.keyboard.press("Escape")
        elif route == "quality":
            tab.locator("#showUnclassified").click()
            tab.locator("#sourceScope summary").click()
            count += audit_both(tab, "quality 展开核验依据")
    assert count == 0, f"axe-core 检出 {count} 项规则与节点违规"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=["chrome", "msedge", "chromium"], default="chrome")
    args = parser.parse_args()
    if not AXE.is_file():
        raise SystemExit("请先在 web/ 运行 npm ci")
    with server("access_admin") as (url, password), sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel)
        try:
            tab = browser.new_page(viewport={"width": 1440, "height": 900})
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
