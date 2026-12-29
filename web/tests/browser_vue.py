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
from collections.abc import Callable, Iterator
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
OFFICE = {"versions", "governance", "updates", "history", "users", "datasets"}
ADMIN = ANALYST | OFFICE
PRIVATE_COPY = re.compile(
    r"教师|随包|五月校正|高值复核版|历史核验版|首批核验|延伸复核|固定历史核验|实时对比基准|清洗主表|阶段[一二]|"
    r"baseline|extended|version_digest|spec_revision|SHA-?256|参数指纹|版本哈希|\b[a-f0-9]{32,64}\b|"
    r"\.(?:xlsx|csv|json|sqlite|db)\b|/(?:Users|private/tmp|home)/|ev_snapshots|ah_active",
    re.I,
)
ENERGY = "新能源汽车"
VEHICLE = "Model Y"


@contextmanager
def server(
    admin_name: str, *, prepare: Callable[[Path, dict[str, str]], None] | None = None
) -> Iterator[tuple[str, str]]:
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
        # 通过本机服务函数初始化隔离库，密码只经标准输入传递。
        password = secrets.token_urlsafe(18)
        subprocess.run(
            [
                sys.executable,
                "-c",
                "from backend.db.migrator import run_migrations; "
                "from backend.services.auth_service import initialize_admin; "
                "run_migrations(); initialize_admin(input(), input())",
            ],
            cwd=ROOT,
            env=env,
            text=True,
            input=f"{admin_name}\n{password}\n",
            check=True,
        )
        if prepare is not None:
            prepare(root, env)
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
                yield url, password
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
    if len(labels) == 1:
        # 单月只有离散点，不应画一段虚构的折线。
        for i in range(len(expected[0])):
            expect(plot.locator("svg circle").nth(i)).to_be_visible()
    else:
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
    if tab.locator("#switchWorkspace").count():
        current = bool(tab.locator(".backOffice").count())
        if current != (path in OFFICE):
            tab.locator("#switchWorkspace").click()
            tab.locator("#versionTable" if not current else "#kpiTotal").wait_for()
    tab.locator(f'.rail a[href="#/{path}"]').click()
    expect(tab.locator(f'.rail a[href="#/{path}"]')).to_have_class(re.compile("router-link-active"))
    tab.locator(ready).first.wait_for()
    expect(tab.locator("main .error, .toast.error")).to_have_count(0)


def menu(tab, names):
    def links():
        return set(
            tab.locator(".rail nav a").evaluate_all("items => items.map(a => a.hash.slice(2))")
        )

    front = links()
    if names == ADMIN:
        assert front == ANALYST - {"datasets"}
        tab.locator("#switchWorkspace").click()
        expect(tab.locator("#versionTable")).to_be_visible()
        assert links() == OFFICE and links() | front == names
        tab.locator("#switchWorkspace").click()
        expect(tab.locator("#kpiTotal")).to_be_visible()
    else:
        expect(tab.locator("#switchWorkspace")).to_have_count(0)
    assert links() == (front if names == ADMIN else names)


def product_copy(tab):
    rendered = tab.locator("body").inner_text()
    match = PRIVATE_COPY.search(rendered)
    assert not match, (tab.url, match.group() if match else "")


def role_pages(tab, names):
    for path, ready in {
        "": "#kpiTotal",
        "analysis": "#monthlyChart .plot",
        "quality": "#qualityGrid",
        "forecast": "#forecastBtn",
        "compare": "#compareBtn",
        "research": "form.panel",
        "reports": "main h2",
        "datasets": "#datasetFile",
    }.items():
        if path in names:
            visit(tab, path, ready)
            expect(tab.locator(".placeholder .spinner")).to_have_count(0)
            product_copy(tab)
            if path == "quality":
                expect(tab.locator("#historyScope,#versionTable,#liveValidation")).to_have_count(0)
                expect(tab.locator("#issueRecords")).to_have_count(int("forecast" in names))
                tab.locator("#sourceScope summary").click()
                expect(tab.locator("#sourceScope")).to_contain_text("原始统计口径未确认")
                product_copy(tab)
    visit(tab, "", "#kpiTotal")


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
    # 首页默认按“新能源汽车”筛选，能源结构只统计新能源类别。
    shares = Counter()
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
            models[energy].add(vehicle)
            if energy not in {"纯电动", "插电式混合动力", "增程式", "氢燃料", "新能源（多种动力）"}:
                continue
            shares[energy] += sales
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
    distribution = [(k, shares[k], len(models[k])) for k, _ in shares.most_common(12)]
    return kpi, sorted(monthly.items()), distribution, sorted(history.items())


def market_controls(tab, initial):
    """组合四项筛选，核对月度样本、排行跳转、重置和移动端导航。"""
    tab.set_viewport_size({"width": 390, "height": 900})
    toggle = btn(tab, "打开导航")
    toggle.click()
    expect(btn(tab, "关闭导航")).to_be_focused()
    drawer = tab.get_by_role("dialog", name="工作区导航")
    expect(drawer).to_have_attribute("aria-modal", "true")
    tab.keyboard.press("Shift+Tab")
    expect(drawer.get_by_role("link").last).to_be_focused()
    tab.keyboard.press("Tab")
    expect(btn(tab, "关闭导航")).to_be_focused()
    tab.keyboard.press("Escape")
    expect(toggle).to_be_focused()
    toggle.click()
    tab.get_by_role("link", name="市场分析", exact=True).click()
    expect(tab.locator("#navigation")).to_be_hidden()
    expect(tab.locator("main h1")).to_be_focused()
    expect(tab.locator("#monthlyChart .plot")).to_be_visible()
    toggle.click()
    tab.get_by_role("link", name="市场总览", exact=True).click()
    expect(tab.locator("#kpiTotal")).to_be_visible()
    tab.set_viewport_size({"width": 1440, "height": 900})
    btn(tab, "折叠导航").click()
    expect(tab.get_by_role("link", name="市场分析", exact=True)).to_be_visible()
    btn(tab, "展开导航").click()
    btn(tab, "跳至页面内容").press("Enter")
    expect(tab.locator("main h1")).to_be_focused()

    def change(action):
        payload = response(tab, "/api/market/overview", action, auth=False).json()
        if payload["scope"]["rows"]:
            kpis(tab, payload["kpis"])
        return payload

    change(btn(tab, "自定义").click)
    change(lambda: tab.get_by_label("起始月份").select_option("2026-01"))
    change(lambda: tab.get_by_label("结束月份").select_option("2026-06"))
    change(lambda: tab.get_by_label("厂商", exact=True).select_option("特斯拉中国"))
    field = tab.locator("#scopeVehicle")
    matches = response(tab, "/api/vehicles", lambda: field.fill(VEHICLE), auth=False)
    assert parse_qs(urlsplit(matches.url).query) == {
        "q": [VEHICLE],
        "energy_type": [ENERGY],
        "maker": ["特斯拉中国"],
        "start": ["2026-01"],
        "end": ["2026-06"],
        "limit": ["12"],
    }
    option = tab.locator("#scopeVehicleOptions").get_by_text(VEHICLE, exact=True)
    change(option.first.click)
    selected = change(lambda: tab.locator("#energyFilter").select_option("纯电动"))
    history = [(m, n) for m, n in expected_market()[3] if "2026-01" <= m <= "2026-06"]
    scope = selected["scope"]
    assert scope["maker"] == "特斯拉中国" and scope["vehicle"] == VEHICLE
    assert scope["months"] == 6 and scope["energy_type"] == "纯电动"
    assert selected["kpis"]["total_sales"] == sum(n for _, n in history)
    assert selected["kpis"]["latest_sales"] == history[-1][1]
    assert (
        len(selected["top_makers"]) == len(selected["top_vehicles"]) == len(selected["energy"]) == 1
    )
    vue_chart(tab, "monthlyChart", [m for m, _ in history], [[n] for _, n in history])
    check_widths(tab, "总览自定义区间")
    assert change(tab.reload) == selected
    expect(tab.locator("#energyFilter")).to_have_value("纯电动")
    with tab.expect_response("**/api/market/ranking?*") as ranked:
        tab.locator(".vehicle-leaders").get_by_role("link", name="完整排行").click()
    assert ranked.value.ok and ranked.value.json()["scope"] == scope
    expect(tab.get_by_role("tab", name="车型销量")).to_have_attribute("aria-selected", "true")
    expect(tab.locator(".rank-bars")).to_contain_text(VEHICLE)
    tab.go_back()
    kpis(tab, selected["kpis"])
    expect(field).to_have_value(VEHICLE)
    missing = change(lambda: tab.locator("#energyFilter").select_option("增程式"))
    assert not missing["scope"]["rows"]
    expect(tab.locator(".empty-state")).to_be_visible()
    expect(tab.locator("#kpiTotal,#monthlyChart,#topVehicles")).to_have_count(0)
    restored = change(tab.locator("#resetFiltersBtn").click)
    assert restored == initial
    expect(tab.locator("#energyFilter")).to_have_value(ENERGY)
    expect(tab.get_by_label("厂商", exact=True)).to_have_value("")
    expect(field).to_have_value("")
    expect(tab.locator("#resetFiltersBtn")).to_be_disabled()
    recent = btn(tab, "近 12 个月")
    change(recent.click)
    for version, start in (("baseline", "2025-06"), ("extended", "2025-11")):
        switched = response(
            tab,
            "/api/market/overview",
            lambda version=version: tab.locator("#dataVersion").select_option(version),
            version=version,
            auth=False,
        ).json()
        assert switched["scope"]["months"] == 12
        assert switched["scope"]["start_month"] == start
        kpis(tab, switched["kpis"])
        expect(recent).to_have_attribute("aria-pressed", "true")
    assert change(tab.locator("#resetFiltersBtn").click) == initial
    print("PASS 导航抽屉与折叠、四项组合筛选、区间排行跳转、空态和一键重置")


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


def check_points(tab, months, series, *, single_forecast=False):
    rows = tab.locator("#forecastPoints tr")
    expect(rows).to_have_count(len(months))
    cells = rows.evaluate_all(
        "rows => rows.map(r => Array.from(r.cells, c => c.textContent.trim()))"
    )
    for i, month in enumerate(months):
        expected = [month, *[f"{v[i]:,}" if v else "—" for v in series]]
        if single_forecast:
            expected.append("统计估计")
        assert cells[i] == expected, cells[i]


def check_predictions(tab, url):
    expected, monthly, distribution, history = expected_market()
    labels = [month for month, _ in history]
    values = [v for _, v in history]
    future = ["2026-11", "2026-12", "2027-01", "2027-02", "2027-03", "2027-04"]
    overview = response(tab, "/api/market/overview", lambda: tab.goto(url + "/"), auth=True).json()
    assert {k: overview["kpis"][k] for k in expected} == expected
    assert overview["scope"] == {
        "start": None,
        "end": None,
        "energy_type": ENERGY,
        "maker": None,
        "vehicle": None,
        "vehicle_ambiguous": False,
        "rows": 17014,
        "months": len(monthly),
        "start_month": monthly[0][0],
        "end_month": monthly[-1][0],
    }
    kpis(tab, overview["kpis"])
    data = {
        "labels": [point["month"] for point in overview["monthly"]],
        "values": [point["sales"] for point in overview["monthly"]],
    }
    assert data == {"labels": [m for m, _ in monthly], "values": [v for _, v in monthly]}
    vue_chart(tab, "monthlyChart", data["labels"], [[v] for _, v in monthly])
    plot = tab.locator("#monthlyChart .plot")
    plot.hover(position={"x": 53, "y": 75})
    expect(plot.locator(".tip")).to_contain_text(monthly[0][0])
    # 能源结构、车型前十、厂商前十都取自同一次总览响应。
    dist = overview["energy"]
    assert [(e["energy_type"], e["sales"], e["vehicles"]) for e in dist] == distribution
    total = sum(n for _, n, _ in distribution)
    assert [e["share"] for e in dist] == [round(100 * n / total, 2) for _, n, _ in distribution]
    assert tab.locator("#energyBars .bar span").all_text_contents() == [
        key for key, _, _ in distribution[:7]
    ]
    assert tab.locator("#energyBars strong").all_text_contents() == [
        f"{n:,}" for _, n, _ in distribution[:7]
    ]
    tab.locator("#energyBars .bar", has_text="纯电动").click()
    share = dist[[e["energy_type"] for e in dist].index("纯电动")]["share"]
    assert share == round(100 * distribution[0][1] / total, 2)
    expect(tab.locator("#energyBars .ring b")).to_have_text(
        f"{share:.2f}".rstrip("0").rstrip(".") + "%"
    )
    expect(tab.locator("#energyBars footer")).to_contain_text("纯电动")
    assert tab.locator("#topVehicles tr td:nth-child(2) a:first-child").all_text_contents() == [
        item["name"] for item in overview["top_vehicles"]
    ]
    assert [
        int(text.replace(",", ""))
        for text in tab.locator("#topVehicles tr td:nth-child(5)").all_text_contents()
    ] == [item["sales"] for item in overview["top_vehicles"]]
    bars = tab.locator(".rank-bars .share-bar")
    assert bars.locator("span:first-child").all_text_contents() == [
        f"{i + 1}. {item['name']}" for i, item in enumerate(overview["top_makers"])
    ]
    assert [int(text.replace(",", "")) for text in bars.locator("b").all_text_contents()] == [
        item["sales"] for item in overview["top_makers"]
    ]
    assert [
        float(text.rstrip("%").replace(",", ""))
        for text in bars.locator("small").all_text_contents()
    ] == [item["share"] for item in overview["top_makers"]]
    # 时间范围预设与图表、表格切换：表格显示最近月份在前的逐月销量和环比。
    recent = response(tab, "/api/market/overview", btn(tab, "近 12 个月").click, auth=True).json()
    assert recent["scope"]["months"] == 12
    kpis(tab, recent["kpis"])
    vue_chart(tab, "monthlyChart", data["labels"][-12:], [[v] for _, v in monthly[-12:]])
    btn(tab, "表格").click()
    expect(tab.locator("#monthlyTable tr")).to_have_count(12)
    rows = tab.locator("#monthlyTable tr").evaluate_all(
        "rows => rows.map(r => Array.from(r.cells, c => c.textContent.trim()))"
    )
    assert [row[1] for row in rows] == [f"{v:,}" for _, v in reversed(monthly[-12:])]
    change = round(100 * (monthly[-1][1] - monthly[-2][1]) / monthly[-2][1], 2)
    assert abs(float(rows[0][2].rstrip("%")) - change) < 0.005, rows[0]
    btn(tab, "图表").click()
    restored = response(tab, "/api/market/overview", btn(tab, "全部").click, auth=True).json()
    assert restored == overview
    kpis(tab, restored["kpis"])
    vue_chart(tab, "monthlyChart", data["labels"], [[v] for _, v in monthly])
    print("PASS 独立核算 KPI、能源结构、127 个月销量和键盘、鼠标、触控查看")
    menu(tab, ANALYST)
    # 打开预测页先读历史数据，不需要用户再次输入默认车型或先执行预测。
    history_response = response(
        tab, "/api/forecast/history", lambda: visit(tab, "forecast", "#vehicleInput"), auth=True
    ).json()
    expect(tab.locator("#vehicleInput")).to_have_value(VEHICLE)
    assert history_response["history_values"] == values
    assert history_response["history_labels"] == labels
    vue_chart(tab, "historyChart", labels, [[n] for n in values])
    expect(tab.locator("#forecastChart")).to_have_count(0)
    tab.locator("#horizonSelect").select_option("6")
    after = response(tab, "/api/forecast", tab.locator("#forecastBtn").click, auth=True)
    before = after.json()
    assert parse_qs(urlsplit(after.url).query) == {
        "vehicle": [VEHICLE],
        "horizon": ["6"],
        "energy_type": [ENERGY],
        "algorithm": ["auto"],
    }
    assert before["vehicle"] == VEHICLE and before["forecast_labels"] == future
    assert before["algorithm"] is None
    assert before["source_digest"] == before["base_file_digest"][:12]
    assert before["version_key"] == "extended"
    # 直接请求测试服务，逐项断言权限与版本冲突。页面自身仍禁止任何非预期错误。
    headers = {
        "Authorization": after.request.headers["authorization"],
        "X-NEV-Version": after.request.headers["x-nev-version"],
    }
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
    check_points(tab, future, [before["forecast_values"]], single_forecast=True)
    tab.locator("details.panel summary").click()
    expect(tab.locator("details.panel tbody tr")).to_have_count(len(values))
    # 历史实线和预测虚线在连接点仅展示实际销量。
    expect(tab.locator("#forecastChart .legend")).to_contain_text("预测销量（统计估计）")
    expect(tab.locator("#forecastChart path[stroke]:not([stroke-dasharray])")).to_have_count(1)
    expect(tab.locator("#forecastChart path[stroke][stroke-dasharray]")).to_have_count(1)
    check_widths(tab, "单车预测结果与样本明细")
    # 手动选择移动平均时，结果应与直接请求指定算法得到的预测一致。
    chosen = tab.request.get(
        url + "/api/forecast",
        params={"vehicle": VEHICLE, "horizon": 6, "energy_type": ENERGY, "algorithm": "移动平均"},
        headers=headers,
    ).json()
    assert chosen["version_digest"] == before["version_digest"]
    assert chosen["model"] == chosen["algorithm"] == "移动平均"
    mean = sum(values[-3:]) / 3
    assert chosen["forecast_values"] == [round(mean)] * 6
    tab.locator("#algorithmSelect").select_option("移动平均")
    named = response(tab, "/api/forecast", tab.locator("#forecastBtn").click, auth=True).json()
    assert named == chosen
    check_points(tab, future, [chosen["forecast_values"]], single_forecast=True)
    expect(tab.locator("#exportXlsxBtn")).to_have_count(0)
    tab.locator("#algorithmSelect").select_option("auto")
    print("PASS 预测流程六步、历史销量、指定算法与自动选择结果一致")
    print("PASS Model Y 单车样本依据和预测边界", list(zip(future, before["forecast_values"])))
    visit(tab, "compare", "#compareVehicleInput")
    tab.locator("#compareVehicleInput").fill(VEHICLE)
    tab.locator("#compareHorizonSelect").select_option("6")
    latest = response(tab, "/api/compare", tab.locator("#compareBtn").click, auth=True).json()
    prior = response(tab, "/api/compare", tab.locator("#compareBtn").click, auth=True).json()
    assert latest["history_labels"] == labels and latest["history_values"] == values
    assert latest["forecast_labels"] == future and latest["test_months"] == 12
    assert latest["train_months"] == len(values) - 12 and len(latest["results"]) == 9
    assert "季节修正加权均值" in {r["algorithm"] for r in latest["results"]}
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
        if result["algorithm"] == "XGBoost" and result["rmse"] is None:
            assert "不可用" in result["status"] or "XGBoost" in (result["reason"] or "")
            assert not result["forecast"] and result["rmse"] is None
            continue
        check_metrics(result, values)
    check_points(tab, future, [r["forecast"] for r in latest["results"]])
    # 排名与表格分开检查，避免显示顺序与指标表头错位。
    winner = best[0]
    row = tab.locator("#compareTable tr").filter(
        has=tab.get_by_text(winner["algorithm"], exact=True)
    )
    expect(row).to_have_count(1)
    for index, key in enumerate(("rmse", "mae", "mape", "smape"), start=2):
        expected_score = f"{winner[key]:,.3f}".rstrip("0").rstrip(".")
        if key in ("mape", "smape"):
            expected_score += "%"
        expect(row.locator(f"td:nth-child({index})")).to_have_text(expected_score)
    for label in ("RMSE", "MAE", "MAPE", "sMAPE", "RMSE"):
        key = label.lower()
        btn(tab.get_by_role("group", name="误差排名指标"), label).click()
        placed = sorted(
            [r for r in latest["results"] if r["status"] == "成功" and r[key] is not None],
            key=lambda r: r[key],
        )
        expect(tab.locator("#scoreRanking li span")).to_have_text([r["algorithm"] for r in placed])
        expect(tab.locator("#scoreRanking li b")).to_have_text(
            [f"{r[key]:,.3f}".rstrip("0").rstrip(".") for r in placed]
        )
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
    check_widths(tab, "模型比较与外推结果")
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
    payload = saved.request.post_data_json
    assert isinstance(payload, dict) and payload["comparison"] == prior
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
    # 从比较页直接采用最低 RMSE 模型，单车预测复用相同输入和算法。
    link = tab.locator('main a[href^="#/forecast?"]').filter(has_text=winner["algorithm"])
    link.click()
    expect(tab.locator("#vehicleInput")).to_have_value(prior["vehicle"])
    expect(tab.locator("#horizonSelect")).to_have_value(str(prior["horizon"]))
    expect(tab.locator("#algorithmSelect")).to_have_value(winner["algorithm"])
    selected = response(tab, "/api/forecast", tab.locator("#forecastBtn").click, auth=True).json()
    assert selected["algorithm"] == selected["model"] == winner["algorithm"]
    assert selected["version_digest"] == prior["version_digest"]
    assert selected["forecast_labels"] == prior["forecast_labels"]
    assert selected["forecast_values"] == winner["forecast"]
    for key in ("mae", "rmse", "mape", "smape"):
        assert selected["metrics"][key] == winner[key]
    check_points(tab, future, [winner["forecast"]], single_forecast=True)
    print("PASS 比较页最低 RMSE 模型用于单车预测，逐月结果和四项指标一致")
    return rid, md


def admin_pages(tab, shots):
    visit(tab, "analysis", "#monthlyChart .plot")
    overview = response(tab, "/api/market/overview", tab.reload, auth=True).json()
    tab.locator("#monthlyChart .plot").wait_for()
    visit(tab, "quality", "#qualityGrid")
    tab.go_back()
    tab.locator("#monthlyChart .plot").wait_for()

    def check_bars(items):
        bars = tab.locator(".rank-bars .share-bar")
        expect(bars.locator("span:first-child")).to_have_text(
            [f"{item['rank']}. {item['name']}" for item in items]
        )
        expect(bars.locator("b")).to_have_text([f"{item['sales']:,}" for item in items])

    def check_table(items):
        rows = tab.locator("#topTable tr")
        expect(rows).to_have_count(len(items))
        expect(rows.locator("td:first-child b")).to_have_text([item["name"] for item in items])
        expect(rows.locator("td:nth-child(3)")).to_have_text(
            [item["energy_type"] for item in items]
        )
        expect(rows.locator("td:nth-child(5)")).to_have_text(
            [f"{item['sales']:,}" for item in items]
        )

    def rank(action, **expected):
        reply = response(tab, "/api/market/ranking", action, auth=True)
        result = reply.json()
        digest = overview["meta"]["version_digest"]
        assert result["meta"]["version_digest"] == digest
        assert parse_qs(urlsplit(reply.url).query)["version_digest"] == [digest]
        assert result["dim"] == "vehicle" and result["scope"]["energy_type"] == ENERGY
        assert {k: result[k] for k in expected} == expected
        check_table(result["items"])
        return result

    def export_csv(**expected):
        with tab.expect_download() as saved:
            result = response(
                tab, "/api/market/export.csv", tab.locator("#exportCsvBtn").click, auth=True
            )
        args = parse_qs(urlsplit(result.url).query)
        assert args["energy_type"] == [ENERGY]
        assert args["version_digest"] == [overview["meta"]["version_digest"]]
        assert all(args.get(k) == [v] for k, v in expected.items()), args
        with saved.value.path().open(encoding="utf-8-sig", newline="") as source:
            return list(csv.DictReader(source))

    # 从实际界面触发的响应核对名次与数值，切换每页条数时应从第一页开始。
    tab.get_by_role("tab", name="车型销量").click()
    first = overview["top_vehicles"]
    assert len(first) == 10
    check_bars(first)
    btn(tab, "表格").click()
    check_table(first)
    size = tab.get_by_label("每页条数")
    expect(size).to_have_value("10")
    second = rank(btn(tab, "下一页").click, page=2, page_size=10)
    twenty = rank(lambda: size.select_option("20"), page=1, page_size=20)
    assert len(twenty["items"]) == 20 and twenty["items"] == first + second["items"]
    assert rank(lambda: size.select_option("10"), page=1, page_size=10)["items"] == first
    check_widths(tab, "车型排行与分页")

    # 第一次选择数值指标按降序，再次选择切换为升序。搜索和导出均保留此顺序。
    share = tab.get_by_role("button", name="市场份额", exact=True)
    for order in ("desc", "asc"):
        ranked = rank(share.click, sort="share", order=order, page=1)
        values = [item["share"] for item in ranked["items"]]
        assert values == sorted(values, reverse=order == "desc")
    tab.get_by_label("搜索车型或厂商").fill("Model")
    matched = rank(btn(tab, "查询").click, q="Model", sort="share", order="asc")
    assert 1 < matched["total"] <= 10
    exported = export_csv(dim="vehicle", q="Model", sort="share", order="asc")
    assert len(exported) == matched["total"]
    assert [(r["车型"], r["厂商"], int(r["区间销量（辆）"])) for r in exported] == [
        (item["name"], item["maker"], item["sales"]) for item in matched["items"]
    ]
    tab.get_by_label("搜索车型或厂商").fill(VEHICLE)
    found = rank(btn(tab, "查询").click, q=VEHICLE)
    expect(tab.locator("#topTable")).to_contain_text(VEHICLE)
    assert 0 < found["total"] <= 10
    # 图表沿用检索结果，切换维度时不应把车名当作厂商筛选条件。
    btn(tab, "图表").click()
    check_bars(found["items"])
    tab.get_by_role("tab", name="厂商销量").click()
    assert len(overview["top_makers"]) == 10
    check_bars(overview["top_makers"])
    makers = export_csv(dim="maker")
    assert len(makers) == overview["kpis"]["maker_count"]
    assert [(r["厂商"], int(r["区间销量（辆）"])) for r in makers[:10]] == [
        (item["name"], item["sales"]) for item in overview["top_makers"]
    ]
    tab.get_by_role("tab", name="能源结构").click()
    distribution = expected_market()[2]
    expect(tab.locator("#energyBars .bar span")).to_have_text([k for k, _, _ in distribution])
    btn(tab, "表格").click()
    energy = tab.locator("#energyTable tr")
    expect(energy).to_have_count(len(distribution))
    expect(energy.locator("td:first-child")).to_have_text([k for k, _, _ in distribution])
    expect(energy.locator("td:nth-child(2)")).to_have_text([f"{n:,}" for _, n, _ in distribution])
    expect(energy.locator("td:last-child")).to_have_text([f"{n:,}" for _, _, n in distribution])
    expect(tab.locator("main")).to_contain_text("统计口径：")
    expect(tab.locator("main .error, .toast.error")).to_have_count(0)
    check_widths(tab, "市场分析")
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
    visit(tab, "versions", "#versionTable")
    expect(tab.locator("#versionTable .edition")).to_have_count(2)
    expect(tab.locator("#versionDifference")).to_contain_text("3,076 条")
    expect(tab.locator("#versionDifference")).to_contain_text("13,213 款")
    expect(tab.locator("#liveValidation")).to_contain_text("99.47%")
    visit(tab, "governance", "#historyScope")
    expect(tab.locator("#historyScope .batch")).to_have_count(4)
    assert downloaded(tab, btn(tab, "下载明细")).stat().st_size > 100
    print(
        "PASS 市场分析维度、排序、检索、导出、质量、研究入口、上传审核删除、计划、配置快照、历史报告、用户停启"
    )
    for path, ready in [
        ("", "#kpiTotal"),
        ("analysis", "#monthlyChart .plot"),
        ("quality", "#qualityGrid"),
        ("forecast", "#forecastBtn"),
        ("compare", "#compareBtn"),
        ("reports", "main h2"),
        ("research", "form.panel"),
        ("datasets", "tbody tr"),
        ("updates", "#carBtn"),
        ("history", "#openHistoryReportBtn"),
        ("users", "tbody tr"),
        ("versions", "#versionTable"),
        ("governance", "#historyScope .batch"),
    ]:
        visit(tab, path, ready)
        if path == "forecast":
            expect(tab.locator("#historyChart .plot")).to_be_visible()
        if path == "compare":
            expect(tab.locator("#compareBtn")).to_be_enabled()
        if shots:
            expect(tab.locator(".toast")).to_have_count(0)
        expect(tab.locator(".placeholder .spinner")).to_have_count(0)
        product_copy(tab)
        check_widths(tab, path or "overview", shots)
    visit(tab, "", "#monthlyChart .plot")
    plot = tab.locator("#monthlyChart .plot")
    plot.tap(position={"x": 53, "y": 80})
    expect(plot.locator(".tip")).to_contain_text("2016-04")
    print("PASS 13 路由 × 1440 / 1024 / 768 / 390 px 无页面横向溢出")


def check_widths(tab, area, shots=None):
    for width in (1440, 1024, 768, 390):
        tab.set_viewport_size({"width": width, "height": 900})
        tab.evaluate(
            "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
        )
        assert tab.evaluate("""() => document.body.scrollWidth <= innerWidth &&
            document.documentElement.scrollWidth <= innerWidth &&
            [...document.querySelectorAll('dialog[open]')].every(
              d => d.scrollWidth <= d.clientWidth + 1 && d.getBoundingClientRect().left >= 0 &&
                   d.getBoundingClientRect().right <= innerWidth)"""), (
            area,
            width,
        )
        if area == "overview":
            expect(tab.locator("#topVehicles tr")).to_have_count(10)
            assert tab.locator(".vehicle-leaders .table-wrap").evaluate(
                "el => el.scrollHeight <= el.clientHeight + 1 && el.scrollWidth <= el.clientWidth + 1"
            ), ("首页前十应完整展开", width)
        if shots:
            tab.screenshot(path=shots / f"{area}-{width}.png", full_page=area == "overview")
    tab.set_viewport_size({"width": 1440, "height": 900})


def guest_pages(tab, url, calls):
    expect(tab.locator(".topbar")).to_contain_text("游客浏览")
    expect(tab.locator("#marketScope")).to_contain_text("17,014 条")
    expect(tab.locator("#marketScope")).to_contain_text("67.15%")
    visit(tab, "analysis", "#monthlyChart .plot")
    visit(tab, "quality", "#qualityGrid")
    expect(tab.locator("#qualityGrid b")).to_have_text(
        ["71,717", ">99.99%", "67.15%", "62.87%", "100%", "23,556"]
    )
    expect(tab.locator("#qualityGrid")).to_contain_text("缺失 21 格")
    expect(tab.locator("#qualityGrid")).to_contain_text("48,161 / 71,717")
    tab.locator("#showUnclassified").click()
    expect(tab.locator("#coverageBreakdown")).to_contain_text("记录月份早于已有证据")
    expect(tab.locator("#coverageBreakdown")).to_contain_text("9,539")
    expect(tab.locator(".legend", has_text="多种能源待核验")).to_contain_text("多种能源待核验")
    expect(tab.locator(".legend", has_text="多种能源待核验")).to_contain_text("16,540")
    expect(tab.locator("#coverageBreakdown")).to_contain_text("7,016")
    expect(tab.locator("#issueRecords")).to_have_count(0)
    tab.locator("#fromMonth").select_option("2026-10")
    expect(tab.locator("#monthRange")).to_contain_text("629 条")
    with (ROOT / "结果数据/分析用销量与能源依据.csv").open(
        encoding="utf-8-sig", newline=""
    ) as source:
        october = [row for row in csv.DictReader(source) if row["年月"] == "2026-10"]
    matched = sum(
        row["能源类别"] not in {"未匹配", "多种能源/待核验", "未注明", ""} for row in october
    )
    expect(tab.locator("#usability ol b")).to_have_text(["1,758", "706", "704", "396", "262"])
    expect(tab.locator("#usability")).to_contain_text("212 个")
    for indicator, expected in (
        ("coverage", [round(100 * matched / len(october), 2)]),
        ("missing", [0]),
        ("pending", [len(october) - matched]),
        ("samples", [len(october), matched]),
    ):
        tab.locator("#qualityMetric").select_option(indicator)
        vue_chart(tab, "coverageTrend", ["2026-10"], [expected])
    expect(tab.locator("#qualityGrid")).to_contain_text("48,161 / 71,717")
    tab.locator("#dataVersion").select_option("baseline")
    expect(tab.locator("#qualityGrid b")).to_have_text(
        ["68,641", ">99.99%", "66.55%", "62.41%", "100%", "22,960"]
    )
    expect(tab.locator("#qualityGrid")).to_contain_text("缺失 20 格")
    tab.locator("#dataVersion").select_option("extended")
    expect(tab.locator("#qualityGrid")).to_contain_text("48,161 / 71,717")
    assert set(calls) <= {
        "/api/versions",
        "/api/filters",
        "/api/overview",
        "/api/monthly",
        "/api/top",
        "/api/energy-distribution",
        "/api/market/overview",
        "/api/market/freshness",
        "/api/vehicles",
        "/api/data-quality",
    }, calls
    tab.goto(url + "/web/#/users")
    tab.locator("#continueGuest").wait_for()
    check_widths(tab, "游客登录")
    tab.locator("#continueGuest").click()
    expect(tab.locator("dialog[open]")).to_have_count(0)
    menu(tab, PUBLIC)
    visit(tab, "", "#kpiTotal")
    print("PASS 游客三页仅请求公开数据，两版覆盖率、四类汇总、月份筛选和取消登录")


def issue_records(tab, admin):
    visit(tab, "quality", "#qualityGrid")
    for kind, total in (("volatility", 6166), ("gap", 2057), ("ambiguous", 1210), ("missing", 21)):
        action = tab.locator(f'#issueDistribution tr[data-kind="{kind}"] button')
        result = response(tab, "/api/data-quality/issues", action.click, auth=True).json()
        assert result["kind"] == kind and result["total"] == total
        expect(tab.locator("#issueRows > tr").first).to_contain_text(
            result["items"][0]["issue_note"]
        )
        product_copy(tab)
        tab.keyboard.press("Escape")
    visit(tab, "analysis", "#monthlyChart .plot")
    visit(tab, "quality", "#qualityGrid")
    tab.locator("#showUnclassified").click()
    first = response(
        tab, "/api/data-quality/issues", tab.locator("#issueRecords").click, auth=True
    ).json()
    assert first["total"] == 23556 and first["page"] == 1
    expect(tab.locator("#issueRows > tr")).to_have_count(20)
    second = response(tab, "/api/data-quality/issues", btn(tab, "下一页").click, auth=True).json()
    assert second["page"] == 2 and second["items"][0] != first["items"][0]
    tab.locator("#issueMonth").select_option("2026-10")
    subset = response(tab, "/api/data-quality/issues", btn(tab, "查询记录").click, auth=True).json()
    assert subset["page"] == 1 and 0 < subset["total"] <= 629
    row = tab.locator("#issueRows > tr").first
    expect(row).to_contain_text("2026年10月")
    expect(row).to_contain_text(subset["items"][0]["reason"])
    check_widths(tab, "质量明细")
    if admin:
        vehicle = subset["items"][0]["vehicle"]
        row.get_by_role("link", name="核对配置").click()
        expect(tab.locator("#specFilter")).to_have_value(vehicle)
        expect(tab.locator("#carSearch")).to_have_value(vehicle)
    else:
        expect(tab.locator("#issueRows a")).to_have_count(0)
        tab.keyboard.press("Escape")
        expect(tab.locator("#issueRecords")).to_be_focused()
        tab.locator("#issueRecords").click()
        expect(tab.locator("#issueMonth")).to_have_value("2026-10")
        tab.keyboard.press("Escape")
    print("PASS 质量明细翻页、月份与角色权限", "管理员" if admin else "分析员")


def run(tab, url, shots, admin):
    calls = []
    tab.on("request", lambda r: calls.append(urlsplit(r.url).path) if "/api/" in r.url else None)
    initial = response(
        tab, "/api/market/overview", lambda: tab.goto(url + "/web/"), auth=False
    ).json()
    menu(tab, PUBLIC)
    assert tab.request.get(url + "/api/forecast?vehicle=Model%20Y").status == 401
    kpis(tab, initial["kpis"])
    for version in ("baseline", "extended"):
        ov = response(
            tab,
            "/api/market/overview",
            lambda version=version: tab.locator("#dataVersion").select_option(version),
            version=version,
            auth=False,
        ).json()
        kpis(tab, ov["kpis"])
    assert initial == ov
    for energy in ("纯电动", "插电式混合动力", ENERGY):
        ov = response(
            tab,
            "/api/market/overview",
            lambda energy=energy: tab.locator("#energyFilter").select_option(energy),
            auth=False,
        ).json()
        kpis(tab, ov["kpis"])
        assert ov["scope"]["energy_type"] == energy
        for key in (
            "all_energy_match_rate",
            "all_sales_volume",
            "all_energy_matched_sales",
            "all_energy_weighted_rate",
            "nev_rows",
            "energy_unmatched_rows",
            "pending_verify_rows",
            "energy_unknown_rows",
        ):
            # 样本概况统计整个数据版本，不随能源筛选变化。
            assert initial["profile"][key] == ov["profile"][key], key
    print("PASS 游客双版本、切换能源与请求头")
    tab.locator("#marketData summary").click()
    expect(tab.locator("#marketData")).to_contain_text("23,064 款")
    expect(tab.locator("#marketData")).to_contain_text("165,474,471 / 263,221,673 辆")
    product_copy(tab)
    role_pages(tab, PUBLIC)
    guest_pages(tab, url, calls)
    market_controls(tab, initial)
    analyst = secrets.token_urlsafe(18)
    viewer = secrets.token_urlsafe(18)
    account(tab, "test_admin", admin, register=False)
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
    role_pages(tab, ANALYST)
    issue_records(tab, False)
    visit(tab, "", "#kpiTotal")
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
    role_pages(tab, VIEWER)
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
    issue_records(tab, True)
    admin_pages(tab, shots)
    logout(tab)
    account(tab, "test_viewer", viewer, register=False)
    visit(tab, "reports", "button.title")
    btn(tab, "详情").click()
    tab.locator("dialog .facts.conditions").wait_for()
    assert not btn(tab, "撤回发布").count() and not btn(tab, "按原输入重跑").count()
    product_copy(tab)
    viewer_md = downloaded(tab, btn(tab, "Markdown")).read_text(encoding="utf-8")
    marker = "\n<details>\n<summary>实验复现信息</summary>"
    assert marker in md and viewer_md == md.split(marker)[0]
    assert not PRIVATE_COPY.search(viewer_md)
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
    print("PASS 游客、管理员、分析员、普通用户，保存快照、发布、下载、撤回及退出")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=["chrome", "msedge", "chromium"], default="chrome")
    parser.add_argument("--shots", type=Path, help="可选，保存各页面截图的空目录")
    args = parser.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
        if any(args.shots.iterdir()):
            raise SystemExit("截图目录必须为空")
    with server("test_admin") as (url, admin), sync_playwright() as playwright:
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
            run(tab, url, args.shots, admin)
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
