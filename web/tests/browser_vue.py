"""Run against a disposable FastAPI instance. See web/README.md."""

from __future__ import annotations

import argparse
import csv
import math
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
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
                            if response.status == 200 and (root / "system.db").is_file():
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
    expect(tab.locator(f'.rail a[href="#/{path}"]')).to_have_class(re.compile("router-link-active"))
    tab.locator(ready).first.wait_for()
    expect(tab.locator("main .error, .toast.error")).to_have_count(0)


def menu(tab, names):
    assert (
        set(tab.locator(".rail nav a").evaluate_all("items => items.map(a => a.hash.slice(2))"))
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


def expected_market():
    """独立读取随包能源依据，按同一截止月汇总。七列销量表尚未统一历史别名。"""
    totals = Counter()
    monthly = Counter()
    vehicles, makers = set(), set()
    models = defaultdict(set)
    history = {}
    with (ROOT / "结果数据/分析用销量与能源依据.csv").open(
        encoding="utf-8-sig", newline=""
    ) as file:
        for row in csv.DictReader(file):
            energy, vehicle, maker = row["能源类别"], row["车型"], row["厂商"]
            month, sales = row["年月"], int(row["销量"])
            totals[energy] += sales
            models[energy].add(vehicle)
            if energy not in {"纯电动", "插电式混合动力", "增程式", "氢燃料", "新能源（多种动力）"}:
                continue
            monthly[month] += sales
            vehicles.add(vehicle)
            makers.add(maker)
            if vehicle == VEHICLE and maker == "特斯拉中国":
                assert month not in history
                history[month] = sales
    assert max(monthly) == "2026-10" and len(monthly) == 127 and len(history) == 69
    kpi = dict(
        total_sales=sum(monthly.values()),
        latest_sales=monthly[max(monthly)],
        vehicle_count=len(vehicles),
        maker_count=len(makers),
        latest_month=max(monthly),
    )
    distribution = [(k, v, len(models[k])) for k, v in totals.most_common(12)]
    return kpi, sorted(monthly.items()), distribution, sorted(history.items())


def check_metrics(result, values):
    actual, train = values[-12:], values[:-12]
    for field, observed, steps in [("validation_forecast", train, 12), ("forecast", values, 6)]:
        raw = result[field + "_raw"]
        assert len(raw) == steps and result[field] == [round(value) for value in raw]
        if result["algorithm"] == "季节性朴素":
            expected = observed[-12:][:steps]
        elif result["algorithm"] == "移动平均":
            expected = [sum(observed[-3:]) / 3] * steps
        else:
            continue
        assert all(math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-9) for a, b in zip(raw, expected))
    pairs = list(zip(actual, result["validation_forecast_raw"]))
    errors = [abs(x - y) for x, y in pairs]
    assert result["mae"] == round(sum(errors) / 12, 3)
    assert result["rmse"] == round(math.sqrt(sum(e * e for e in errors) / 12), 3)
    assert result["mape"] == round(sum(abs(x - y) / x for x, y in pairs) * 100 / 12, 3)
    assert result["smape"] == round(
        sum(200 * abs(x - y) / (x + y + 1e-9) for x, y in pairs) / 12, 3
    )


def check_points(tab, months, series):
    rows = tab.locator("#forecastPoints tr")
    expect(rows).to_have_count(len(months))
    cells = rows.evaluate_all(
        "rows => rows.map(r => Array.from(r.cells, c => c.textContent.trim()))"
    )
    for i, month in enumerate(months):
        assert cells[i] == [month, *[f"{v[i]:,}" if v else "—" for v in series]], cells[i]


def check_predictions(tab, url):
    expected, monthly, distribution, history = expected_market()
    labels = [month for month, _ in history]
    values = [v for _, v in history]
    future = ["2026-11", "2026-12", "2027-01", "2027-02", "2027-03", "2027-04"]
    with (
        tab.expect_response("**/api/monthly?*") as sequence,
        tab.expect_response("**/api/energy-distribution") as bars,
    ):
        overview = response(tab, "/api/overview", lambda: tab.goto(url + "/"), auth=True).json()
    assert {k: overview[k] for k in expected} == expected
    kpis(tab, expected)
    data = sequence.value.json()
    assert data == {"labels": [m for m, _ in monthly], "values": [v for _, v in monthly]}
    vue_chart(tab, "monthlyChart", data["labels"], [[v] for _, v in monthly])
    plot = tab.locator("#monthlyChart .plot")
    plot.hover(position={"x": 53, "y": 75})
    expect(plot.locator(".tip")).to_contain_text(monthly[0][0])
    dist = bars.value.json()
    assert list(zip(dist["labels"], dist["sales"], dist["vehicles"], strict=True)) == distribution
    assert tab.locator("#energyBars .bar span").all_text_contents() == [
        key for key, _, _ in distribution[:7]
    ]
    assert tab.locator("#energyBars strong").all_text_contents() == [
        f"{n:,}" for _, n, _ in distribution[:7]
    ]
    print("PASS 独立核算 KPI、能源结构、127 个月销量和键盘、鼠标、触控查看")
    menu(tab, ANALYST)
    visit(tab, "forecast", "#vehicleInput")
    tab.locator("#vehicleInput").fill(VEHICLE)
    tab.locator("#horizonSelect").select_option("6")
    after = response(tab, "/api/forecast", tab.locator("#forecastBtn").click, auth=True)
    before = after.json()
    assert parse_qs(urlsplit(after.url).query) == {
        "vehicle": [VEHICLE],
        "horizon": ["6"],
        "energy_type": [ENERGY],
    }
    assert before["vehicle"] == VEHICLE and before["forecast_labels"] == future
    assert before["source_digest"] == before["base_file_digest"][:12]
    assert before["version_key"] == "extended"
    # 直接请求测试服务，逐项断言权限与版本冲突。页面自身仍禁止任何非预期错误。
    headers = {"Authorization": after.request.headers["authorization"]}
    assert tab.request.get(url + "/api/admin/users", headers=headers).status == 403
    assert (
        tab.request.get(url + "/api/forecast?vehicle=UnknownModel1234", headers=headers).status
        == 404
    )
    assert before["history_labels"] == labels and before["history_values"] == values
    assert before["model"] == "SARIMA(1,1,1)(1,1,1,12)"
    assert before["forecast_values"] == [42890, 52731, 14136, 14140, 36259, 15351]
    vue_chart(
        tab, "forecastChart", labels + future, [[n] for n in values + before["forecast_values"]]
    )
    check_points(tab, future, [before["forecast_values"]])
    tab.locator("details.panel summary").click()
    expect(tab.locator("details.panel tbody tr")).to_have_count(len(values))
    print("PASS Model Y 单车样本依据和预测边界", list(zip(future, before["forecast_values"])))
    visit(tab, "compare", "#compareVehicleInput")
    tab.locator("#compareVehicleInput").fill(VEHICLE)
    tab.locator("#compareHorizonSelect").select_option("6")
    latest = response(tab, "/api/compare", tab.locator("#compareBtn").click, auth=True).json()
    prior = response(tab, "/api/compare", tab.locator("#compareBtn").click, auth=True).json()
    assert latest["history_labels"] == labels and latest["history_values"] == values
    assert latest["forecast_labels"] == future and latest["test_months"] == 12
    assert latest["train_months"] == len(values) - 12 and len(latest["results"]) == 8
    assert latest["source_digest"] == before["source_digest"]
    assert latest["version_digest"] == before["version_digest"]
    conflict = tab.request.post(
        url + "/api/forecast-runs",
        headers={**headers, "X-NEV-Version": "baseline"},
        data={"comparison": latest},
    )
    assert conflict.status == 409 and "重新" in conflict.json()["detail"]
    best = sorted((r for r in prior["results"] if r["status"] == "成功"), key=lambda r: r["rmse"])[
        :3
    ]
    assert best[0]["algorithm"] == latest["best_by_rmse"] == "季节性朴素"
    for result in latest["results"]:
        if result["algorithm"] == "XGBoost" and result["status"].startswith("不可用"):
            assert not result["forecast"] and result["rmse"] is None
            continue
        check_metrics(result, values)
    check_points(tab, future, [r["forecast"] for r in latest["results"]])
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
                    math.isclose(x, y, rel_tol=1e-12, abs_tol=1e-9) for x, y in zip(value, now[key])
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
    check_points(
        tab, labels[-12:], [values[-12:], *[r["validation_forecast"] for r in latest["results"]]]
    )
    first = prior["train_months"]
    vue_chart(
        tab,
        "compareChart",
        prior["history_labels"],
        [
            [n] + ([r["validation_forecast"][i - first] for r in best] if i >= first else [])
            for i, n in enumerate(prior["history_values"])
        ],
    )
    print(
        "PASS API、逐月图表、预测与回测表格、原始误差",
        len(monthly),
        "个月",
    )
    saved = response(tab, "/api/forecast-runs", tab.locator("#saveRunBtn").click, auth=True)
    assert saved.request.post_data_json["comparison"] == prior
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
    tab.reload()
    tab.locator("#topTable tr").first.wait_for()
    visit(tab, "quality", "#qualityGrid")
    tab.go_back()
    tab.locator("#topTable tr").first.wait_for()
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
    analyst_row = tab.locator("tr").filter(has=tab.get_by_label("test_analyst 的角色"))
    analyst_row.get_by_role("button", name="停用", exact=True).click()
    expect(analyst_row).to_contain_text("已禁用")
    analyst_row.get_by_role("button", name="启用", exact=True).click()
    expect(analyst_row).to_contain_text("正常启用")
    print("PASS 市场检索、质量、研究入口、上传审核删除、计划、配置快照、历史报告、用户停启")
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
    visit(tab, "", "#monthlyChart .plot")
    plot = tab.locator("#monthlyChart .plot")
    plot.tap(position={"x": 53, "y": 80})
    expect(plot.locator(".tip")).to_contain_text("2016-04")
    print("PASS 11 路由 × 1440 / 1024 / 768 / 390 px 无页面横向溢出")


def run(tab, url, shots):
    initial = response(tab, "/api/overview", lambda: tab.goto(url + "/web/"), auth=False).json()
    menu(tab, PUBLIC)
    assert tab.request.get(url + "/api/forecast?vehicle=Model%20Y").status == 401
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
    rid, md = check_predictions(tab, url)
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
    account(tab, "test_admin", admin, register=False)
    tab.goto(f"{url}/web/#/reports?id={rid}")
    tab.locator("dialog .facts.conditions").wait_for()
    btn(tab, "撤回发布").click()
    btn(tab, "发布报告").wait_for()
    btn(tab, "关闭").click()
    logout(tab)
    account(tab, "test_viewer", viewer, register=False)
    visit(tab, "reports", "main h2 .tag")
    expect(tab.locator("main h2 .tag")).to_have_text("0 条")
    logout(tab)
    print("PASS 访客、管理员、分析员、只读用户，保存快照、发布、下载、撤回及退出")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=["chrome", "msedge", "chromium"], default="chrome")
    parser.add_argument("--shots", type=Path, help="可选，保存各页面截图的空目录")
    args = parser.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
        if any(args.shots.iterdir()):
            raise SystemExit("截图目录必须为空")
    with server() as url, sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel, headless=True)
        print(args.channel, browser.version)
        tab = browser.new_page(viewport={"width": 1440, "height": 900}, has_touch=True)

        tab.set_default_timeout(90000)
        expect.set_options(timeout=20000)
        errors = []
        tab.on(
            "request",
            lambda req: (
                errors.append(req.url)
                if urlsplit(req.url).path.startswith(("/legacy", "/static/"))
                else None
            ),
        )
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
