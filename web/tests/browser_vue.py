"""Run against a disposable FastAPI instance. See web/README.md."""

from __future__ import annotations

import argparse
import math
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen
from zipfile import ZipFile

from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
KPI = {
    "kpiTotal": "total_sales",
    "kpiLatest": "latest_sales",
    "kpiMakers": "maker_count",
    "kpiVehicles": "vehicle_count",
}
PUBLIC = {"", "analysis", "quality"}
VIEWER = PUBLIC | {"reports"}
ANALYST = VIEWER | {"forecast", "compare", "datasets", "research"}
ADMIN = ANALYST | {"updates", "history", "users"}
ENERGY = "新能源汽车"
VEHICLE = "Model Y"


@contextmanager
def server():
    """No external URL parameter: mutations are permitted only on the fresh DB."""
    if not (ROOT / "web/dist/index.html").is_file():
        raise SystemExit("请先在 web/ 运行 npm run build")
    with tempfile.TemporaryDirectory(prefix="nev-browser-") as temp:
        root = Path(temp)
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("NEV_") and k not in {"SALES_FILE", "SPECS_FILE"}
        }
        env.update(
            NEV_DB_FILE=str(root / "system.db"),
            NEV_UPLOAD_DIR=str(root / "uploads"),
            NEV_UPDATES_DIR=str(root / "updates"),
            NEV_BACKUP_DIR=str(root / "backups"),
            NEV_LOG_DIR=str(root / "logs"),
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        with (root / "server.log").open("w+") as log:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "backend.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--no-access-log",
                ],
                cwd=ROOT,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            try:
                for _ in range(480):
                    if proc.poll() is not None:
                        raise RuntimeError("临时服务启动失败")
                    try:
                        with urlopen(url + "/web/", timeout=2) as response:
                            if (
                                response.status == 200
                                and (root / "system.db").is_file()
                            ):
                                break
                    except (URLError, TimeoutError):
                        pass
                    time.sleep(0.25)
                else:
                    raise RuntimeError("临时服务未就绪")
                yield url
            except Exception:
                log.seek(0)
                print(log.read()[-1800:], file=sys.stderr)
                raise
            finally:
                proc.terminate()
                try:
                    proc.wait(12)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


# Record rendered legacy Canvas paths without modifying any HTTP response.
CANVAS = """
window.drawn = {};
const ctx = CanvasRenderingContext2D.prototype;
for (const k of ['clearRect','beginPath','moveTo','lineTo','stroke']) {
  const original = ctx[k];
  ctx[k] = function(...a) {
    const id = this.canvas.id;
    if (k === 'clearRect') window.drawn[id] = {height:a[3], paths:[]};
    if (k === 'beginPath') this.points = [];
    if (k === 'moveTo' || k === 'lineTo') this.points?.push(a);
    if (k === 'stroke' && this.lineWidth >= 2 && this.points?.length && window.drawn[id])
      window.drawn[id].paths.push(this.points);
    return original.apply(this,a);
  }
}
"""


def legacy_chart(tab, chart, expected):
    tab.wait_for_function("id => window.drawn[id]?.paths.length", arg=chart)
    result = tab.evaluate("id => window.drawn[id]", chart)
    paths = result["paths"]
    # Invert frontend/js/components/chart.js's linear Y scale. The two charts
    # use different axes, so compare quantities, not CSS pixels.
    height = result["height"] - 28 - 36
    maximum = 1.12 * max(v for series in expected for v in series)
    assert len(paths) == len(expected)
    for path, series in zip(paths, expected):
        assert len(path) == len(series), (chart, len(path), len(series))
        for (_, y), value in zip(path, series):
            assert math.isclose(
                (28 + height - y) / height * maximum, value, abs_tol=1e-4
            )


def vue_chart(tab, chart, labels, expected):
    """Read every visible SVG tooltip through the same arrow-key path as users."""
    plot = tab.locator("#" + chart + " .plot")
    expect(plot.locator("svg path[stroke]").first).to_be_visible()
    rows = plot.evaluate(
        """async (el,n) => {
      const key = k => el.dispatchEvent(new KeyboardEvent('keydown',{key:k}));
      key('Escape');
      await Promise.resolve();
      const rows = [];
      for (let i=0; i<n; ++i) {
        key('ArrowRight');
        await Promise.resolve();
        const tip = el.querySelector('.tip');
        rows.push([tip.firstElementChild.textContent, ...Array.from(tip.querySelectorAll(':scope > div > b'),
          b => Number(b.textContent.replaceAll(',', '').split(' ')[0]))]);
      }
      key('Escape');
      return rows;
    }""",
        len(labels),
    )
    assert len(rows) == len(labels) == len(expected), chart
    for row, label, values in zip(rows, labels, expected):
        assert row == [label, *values], (chart, row, label, values)


def response(tab: Page, path, action, version="extended", auth=None):
    with tab.expect_response(lambda r: urlsplit(r.url).path == path) as seen:
        action()
    result = seen.value
    assert result.ok, (path, result.status)
    headers = result.request.headers
    assert headers.get("x-nev-version") == version, path
    if auth is not None:
        assert headers.get("authorization", "").startswith("Bearer ") == auth, path
    return result


def visit(tab: Page, path: str, ready: str):
    tab.locator(f'.rail a[href="#/{path}"]').click()
    expect(tab.locator(f'.rail a[href="#/{path}"]')).to_have_class(
        re.compile("router-link-active")
    )
    tab.locator(ready).first.wait_for()
    expect(tab.locator("main .error, .toast.error")).to_have_count(0)


def menu(tab, names):
    assert (
        set(
            tab.locator(".rail nav a").evaluate_all(
                "items => items.map(a => a.hash.slice(2))"
            )
        )
        == names
    )


def btn(tab, text):
    return tab.get_by_role("button", name=text, exact=True).first


def downloaded(tab, button):
    with tab.expect_download() as dl:
        button.click()
    path = dl.value.path()
    assert path.stat().st_size > 0
    return path


def account(tab, name, password, register=True):
    tab.locator("#openAuthBtn").click()
    if register:
        tab.locator("#registerTab").click()
    tab.locator("#authUsername").fill(name)
    tab.locator("#authPassword").fill(password)
    tab.locator("#authSubmitBtn").click()
    expect(tab.locator(".identity b")).to_have_text(name)
    tab.locator("#kpiTotal").wait_for()


def logout(tab):
    tab.locator("#logoutBtn").click()
    tab.locator("#openAuthBtn").wait_for()
    tab.locator("#kpiTotal").wait_for()
    menu(tab, PUBLIC)


def kpis(tab, overview):
    for key, field in KPI.items():
        expect(tab.locator("#" + key)).to_have_text(f"{overview[field]:,}")


def parity(tab, url):
    # The legacy page eagerly runs comparison and single-vehicle forecasts on
    # login. Wait until both finish before submitting the controlled input.
    with (
        tab.expect_response(lambda r: urlsplit(r.url).path == "/api/monthly") as months,
        tab.expect_response(
            lambda r: urlsplit(r.url).path == "/api/compare"
        ) as old_compare,
    ):
        ov = response(tab, "/api/overview", lambda: tab.goto(url + "/legacy")).json()
    tab.locator("#forecastResult:not(.hidden)").wait_for()
    assert tab.locator("#energyFilter").input_value() == ENERGY
    kpis(tab, ov)
    monthly = months.value.json()
    legacy_chart(tab, "monthlyChart", [monthly["values"]])
    tab.locator("#vehicleInput").fill(VEHICLE)
    tab.locator("#horizonSelect").select_option("6")
    old = response(tab, "/api/forecast", tab.locator("#forecastBtn").click, auth=True)
    before = old.json()
    assert before["vehicle"] == VEHICLE
    expect(tab.locator("#fModel")).to_have_text(before["model"])
    legacy_chart(
        tab,
        "forecastChart",
        [
            before["history_values"],
            [before["history_values"][-1], *before["forecast_values"]],
        ],
    )
    old_points = tab.locator("#forecastPoints b").all_text_contents()
    prior = old_compare.value.json()
    assert prior["vehicle"] == VEHICLE
    best = sorted(
        (r for r in prior["results"] if r["status"] == "成功"), key=lambda r: r["rmse"]
    )[:3]
    assert best and prior["forecast_labels"]
    legacy_chart(
        tab,
        "compareChart",
        [
            prior["history_values"],
            *[[prior["history_values"][-1], *r["forecast"]] for r in best],
        ],
    )
    old_bars = tab.locator("#energyBars .bar-value").all_text_contents()

    new = response(tab, "/api/overview", lambda: tab.goto(url + "/"), auth=True)
    assert new.json() == ov
    kpis(tab, ov)
    vue_chart(tab, "monthlyChart", monthly["labels"], [[n] for n in monthly["values"]])
    bars = tab.locator("#energyBars strong").all_text_contents()
    assert bars and bars == old_bars, (bars, old_bars)
    print(
        "PASS 旧 Canvas 与 Vue SVG 逐月核对",
        ENERGY,
        ov["latest_month"],
        {name: ov[key] for name, key in KPI.items()},
        "能源条数",
        len(bars),
    )
    menu(tab, ANALYST)
    visit(tab, "forecast", "#vehicleInput")
    tab.locator("#vehicleInput").fill(VEHICLE)
    after = response(tab, "/api/forecast", tab.locator("#forecastBtn").click, auth=True)
    assert parse_qs(urlsplit(after.url).query) == parse_qs(urlsplit(old.url).query)
    assert before == after.json()
    vue_chart(
        tab,
        "forecastChart",
        before["history_labels"] + before["forecast_labels"],
        [[n] for n in before["history_values"] + before["forecast_values"]],
    )
    points = tab.locator("#forecastPoints td:nth-child(2)").all_text_contents()
    assert [v + " 辆" for v in points] == old_points
    print(
        "PASS",
        VEHICLE,
        before["model"],
        "历史",
        len(before["history_values"]),
        "外推",
        list(zip(before["forecast_labels"], before["forecast_values"])),
    )
    visit(tab, "compare", "#compareVehicleInput")
    latest = response(
        tab, "/api/compare", tab.locator("#compareBtn").click, auth=True
    ).json()
    for key in (
        "history_values",
        "forecast_labels",
        "vehicle",
        "horizon",
        "best_by_rmse",
    ):
        assert latest[key] == prior[key], key
    assert len(latest["results"]) == len(prior["results"])
    for earlier, now in zip(prior["results"], latest["results"]):
        for key, value in earlier.items():
            if key.endswith("_raw"):
                # Parallel tree reductions may differ in the final floating-point bits.
                assert len(value) == len(now[key])
                assert all(
                    math.isclose(x, y, rel_tol=1e-12, abs_tol=1e-9)
                    for x, y in zip(value, now[key])
                ), (earlier["algorithm"], key)
            else:
                assert value == now[key], (earlier["algorithm"], key, value, now[key])
    vue_chart(
        tab,
        "compareChart",
        prior["history_labels"] + prior["forecast_labels"],
        [[n] for n in prior["history_values"]]
        + [[r["forecast"][i] for r in best] for i in range(prior["horizon"])],
    )
    btn(tab, "查看回测").click()
    first = prior["train_months"]
    vue_chart(
        tab,
        "compareChart",
        prior["history_labels"],
        [
            [n]
            + (
                [r["validation_forecast"][i - first] for r in best]
                if i >= first
                else []
            )
            for i, n in enumerate(prior["history_values"])
        ],
    )
    print(
        "PASS 新旧 KPI、能源结构、逐月图表、单车预测、多模型对比",
        len(monthly["labels"]),
        "个月",
    )
    saved = response(
        tab, "/api/forecast-runs", tab.locator("#saveRunBtn").click, auth=True
    )
    assert saved.request.post_data_json["comparison"] == latest
    rid = saved.json()["id"]
    md = downloaded(tab, tab.locator("#exportMdBtn")).read_text(encoding="utf-8")
    assert VEHICLE in md
    with ZipFile(downloaded(tab, tab.locator("#exportXlsxBtn"))) as book:
        assert book.testzip() is None and "xl/workbook.xml" in book.namelist()
    print(
        "PASS 完整对比快照、Markdown、XLSX",
        rid,
        "前 3 条曲线",
        [r["algorithm"] for r in best],
    )
    return rid, md


def admin_pages(tab, shots):
    visit(tab, "analysis", "#topTable tr")
    tab.get_by_label("榜单长度").select_option("10")
    expect(tab.locator("#topTable tr")).to_have_count(10)
    tab.locator(".makers summary").click()
    tab.locator(".makers tr").first.wait_for()
    tab.get_by_label("查找车系").fill(VEHICLE)
    btn(tab, "检索").click()
    tab.locator("tr", has_text=VEHICLE).first.wait_for()
    visit(tab, "quality", "#qualityGrid")
    visit(tab, "research", "form.panel")
    visit(tab, "datasets", "tbody tr")
    tab.locator("#datasetFile").set_input_files(
        {
            "name": "fixture.csv",
            "mimeType": "text/csv",
            "buffer": "车型,月份,销量\n测试,2020-01,300".encode(),
        }
    )
    tab.locator("#uploadDatasetBtn").click()
    btn(tab, "通过审核").click()
    expect(tab.locator("dialog .tag").first).to_have_text("已审核通过")
    btn(tab, "删除归档").click()
    tab.locator("dialog").wait_for(state="detached")
    visit(tab, "updates", "#saveScheduleBtn")
    tab.locator("#scheduleEnabled").uncheck()
    tab.locator("#hours").fill("72")
    response(
        tab,
        "/api/update-center/schedule",
        tab.locator("#saveScheduleBtn").click,
        auth=True,
    )
    tab.locator("#carSearch").fill("比亚迪")
    tab.locator("#carBtn").click()
    tab.locator("#carPick").wait_for()
    btn(tab, "查看配置").click()
    tab.locator("dialog tbody tr").first.wait_for()
    assert downloaded(tab, btn(tab, "导出本页")).stat().st_size > 300
    tab.keyboard.press("Escape")
    visit(tab, "history", "#openHistoryReportBtn")
    btn(tab, "预览报告").click()
    frame = tab.frame_locator("iframe")
    frame.locator("#q").wait_for()
    frame.locator("tbody tr").first.wait_for()
    btn(tab, "关闭").click()
    downloaded(tab, btn(tab, "下载文件"))
    visit(tab, "users", "tbody tr")
    print("PASS 市场检索、质量、研究入口、上传审核删除、计划、配置快照、历史报告、用户")
    for path, ready in [
        ("", "#kpiTotal"),
        ("analysis", "#topTable tr"),
        ("quality", "#qualityGrid"),
        ("forecast", "#forecastBtn"),
        ("compare", "#compareBtn"),
        ("reports", "main h2"),
        ("research", "form.panel"),
        ("datasets", "tbody tr"),
        ("updates", "#carBtn"),
        ("history", "#openHistoryReportBtn"),
        ("users", "tbody tr"),
    ]:
        visit(tab, path, ready)
        expect(tab.locator(".placeholder .spinner")).to_have_count(0)
        for width in (1440, 1024, 768, 390):
            tab.set_viewport_size({"width": width, "height": 900})
            tab.evaluate(
                "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
            )
            assert tab.evaluate("document.body.scrollWidth <= innerWidth"), (
                path,
                width,
            )
            if shots:
                tab.screenshot(path=shots / f"{path or 'overview'}-{width}.png")
        tab.set_viewport_size({"width": 1440, "height": 900})
    print("PASS 11 路由 × 1440 / 1024 / 768 / 390 px 无页面横向溢出")


def run(tab, url, shots):
    initial = response(
        tab, "/api/overview", lambda: tab.goto(url + "/web/"), auth=False
    ).json()
    menu(tab, PUBLIC)
    kpis(tab, initial)
    for version in ("baseline", "extended"):
        ov = response(
            tab,
            "/api/overview",
            lambda version=version: tab.locator("#dataVersion").select_option(version),
            version=version,
            auth=False,
        ).json()
        kpis(tab, ov)
    assert initial == ov
    for energy in ("纯电动", ENERGY):
        ov = response(
            tab,
            "/api/overview",
            lambda energy=energy: tab.locator("#energyFilter").select_option(energy),
            auth=False,
        ).json()
        kpis(tab, ov)
    print("PASS 访客双版本、切换能源与请求头")
    admin = secrets.token_urlsafe(18)
    analyst = secrets.token_urlsafe(18)
    viewer = secrets.token_urlsafe(18)
    account(tab, "test_admin", admin)
    menu(tab, ADMIN)
    logout(tab)
    account(tab, "test_analyst", analyst)
    menu(tab, VIEWER)
    logout(tab)
    account(tab, "test_admin", admin, register=False)
    visit(tab, "users", "tbody tr")
    row = tab.locator("tr").filter(has=tab.get_by_label("test_analyst 的角色"))
    row.locator("select").select_option("analyst")
    row.get_by_role("button", name="保存角色").click()
    expect(row.locator("select")).to_have_value("analyst")
    expect(tab.locator(".toast")).to_contain_text("已更新用户")
    logout(tab)
    account(tab, "test_analyst", analyst, register=False)
    menu(tab, ANALYST)
    rid, md = parity(tab, url)
    visit(tab, "reports", "button.title")
    btn(tab, "详情").click()
    tab.locator("dialog .facts.conditions").wait_for()
    assert not btn(tab, "发布报告").count()
    btn(tab, "关闭").click()
    tab.locator("dialog").wait_for(state="detached")
    btn(tab, "算法目录").click()
    tab.locator("tbody tr").first.wait_for()
    logout(tab)
    account(tab, "test_viewer", viewer)
    menu(tab, VIEWER)
    visit(tab, "reports", "main h2")
    expect(tab.locator("main h2 .tag")).to_have_text("0 条")
    logout(tab)
    account(tab, "test_admin", admin, register=False)
    visit(tab, "reports", "button.title")
    btn(tab, "详情").click()
    response(
        tab,
        f"/api/admin/forecast-runs/{rid}/publish",
        btn(tab, "发布报告").click,
        auth=True,
    )
    btn(tab, "撤回发布").wait_for()
    btn(tab, "关闭").click()
    tab.locator("dialog").wait_for(state="detached")
    admin_pages(tab, shots)
    logout(tab)
    account(tab, "test_viewer", viewer, register=False)
    visit(tab, "reports", "button.title")
    btn(tab, "详情").click()
    tab.locator("dialog .facts.conditions").wait_for()
    assert not btn(tab, "撤回发布").count() and not btn(tab, "按原输入重跑").count()
    assert downloaded(tab, btn(tab, "Markdown")).read_text(encoding="utf-8") == md
    btn(tab, "关闭").click()
    tab.locator("dialog").wait_for(state="detached")
    logout(tab)
    print("PASS 访客、管理员、分析员、只读用户；保存快照、发布、下载及退出")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--channel", choices=["chrome", "msedge", "chromium"], default="chrome"
    )
    parser.add_argument("--shots", type=Path, help="可选，保存各页面截图的空目录")
    args = parser.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
        if any(args.shots.iterdir()):
            raise SystemExit("截图目录必须为空")
    with server() as url, sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel, headless=True)
        print(args.channel, browser.version)
        tab = browser.new_page(viewport={"width": 1440, "height": 900})
        tab.add_init_script(CANVAS)
        tab.set_default_timeout(90000)
        expect.set_options(timeout=20000)
        errors = []
        tab.on("pageerror", lambda error: errors.append(str(error)))
        tab.on(
            "console",
            lambda msg: errors.append(msg.text[:250]) if msg.type == "error" else None,
        )
        tab.on(
            "response",
            lambda r: errors.append((r.status, r.url)) if r.status >= 400 else None,
        )
        tab.on("dialog", lambda dialog: dialog.accept())
        try:
            run(tab, url, args.shots)
            assert not errors, errors
            print("PASS 无未捕获异常、控制台报错或 HTTP 错误")
        except Exception:
            print(
                "页面",
                tab.url,
                "错误",
                errors,
                tab.locator(".error").all_text_contents(),
            )
            if args.shots:
                tab.screenshot(path=args.shots / "failure.png")
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    main()
