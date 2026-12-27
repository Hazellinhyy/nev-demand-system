"""独立研究模式与正式销量互不覆盖。测试统一使用临时用户和隔离库。"""

import hashlib
import io
import json
import re

import openpyxl
import pytest
from fastapi.testclient import TestClient

from backend.core import config
from backend.core.config import RESEARCH_DIR
from backend.core.database import db_conn
from backend.domain.research import STAGES, _features, _scenario, score
from backend.main import app
from backend.services import auth_service, research_collection
from backend.services import update_worker as update_center


def ok(response):
    assert response.status_code == 200, response.text[:300]
    return response.json()


def login(name, *, admin=False):
    client = TestClient(app, headers={"X-NEV-Version": "extended"})
    data = dict(username=name, password="TestPass123")
    if admin:
        auth_service.initialize_admin(**data)
    else:
        ok(client.post("/api/auth/register", json=data))
    auth = ok(client.post("/api/auth/login", json=data))
    client.headers.update({"Authorization": "Bearer " + auth["token"]})
    return client, auth["user"]


@pytest.fixture
def api(isolated_local_db):
    return login("lab_admin", admin=True)[0]


def books(api):
    return ok(api.get("/api/research/overview"))["books"]


def post_book(api, book, **kwargs):
    return ok(api.post("/api/research/" + book["kind"], json=dict(book=book["key"], **kwargs)))


def test_role_matrix_and_versions(api):
    viewer, user = login("lab_viewer")
    url = "/api/research/overview"
    assert TestClient(app).get(url).status_code == 401
    assert viewer.get(url).status_code == 403
    ok(api.patch(f"/api/admin/users/{user['id']}", json={"role": "analyst"}))
    assert viewer.post("/api/research/sync").status_code == 403
    assert (
        viewer.post(
            "/api/research/collect",
            json={
                "domain": "battery",
                "month": "2026-08",
                "url": "https://example.org/",
            },
        ).status_code
        == 403
    )
    baseline = ok(viewer.get(url, headers={"X-NEV-Version": "baseline"}))
    assert baseline["version_key"] == "baseline"
    assert sum(b.get("matched", 0) for b in baseline["books"]) == 116
    summary = ok(viewer.get(url))
    assert len(summary["books"]) == 5 and summary["supplement_count"] == 86
    assert sum(b.get("matched", 0) for b in summary["books"]) == 132
    assert sum(b.get("forecasts", 0) for b in summary["books"]) == 24
    assert not any(b.get("conflicts") for b in summary["books"])
    assert viewer.get(url + "?release_id=9000").status_code == 404


def test_five_uploads_idempotent_with_archive_details(api):
    archives = ok(api.get("/api/datasets"))["system_assets"]
    assert sum(row["asset_key"].startswith("teacher_") for row in archives) == 5
    for a in archives:
        for key in ("name", "source_type", "status", "usage_scope", "time_range"):
            assert not any(
                word in a[key] for word in ("教师", ".csv", ".xlsx", "baseline", "extended")
            )
    assert {a["unit"] for a in archives} >= {"条", "款", "个月"}
    assert all(a["updated_at"] is None for a in archives if a["source_type"] == "新增采集数据")
    for file in RESEARCH_DIR.glob("*.xlsx"):
        content = file.read_bytes()

        def upload():
            return ok(api.post("/api/datasets/upload", files={"file": (file.name, content)}))

        first = upload()
        assert upload()["id"] == first["id"]
        detail = ok(api.get("/api/datasets/" + str(first["id"])))
        assert detail["quality_report"]["field_mapping_ready"]
        assert detail["row_count"] in (39, 53)
        assert detail["sha256"] == hashlib.sha256(content).hexdigest()
        assert detail["columns"] == first["columns"]
    assert len(list(config.UPLOAD_DIR.iterdir())) == 5
    assert len(ok(api.get("/api/datasets"))["items"]) == 5


def _revision(file, sheet, key, value):
    book = openpyxl.load_workbook(file)
    book[sheet][key] = value
    buf = io.BytesIO()
    book.save(buf)
    book.close()
    return buf.getvalue()


def test_invalid_mixed_data_and_denominator_rejected(api):
    car = next(RESEARCH_DIR.glob("零跑*.xlsx"))
    battery = next(RESEARCH_DIR.glob("202*.xlsx"))
    for p, sheet, key, value in [
        (car, "预测结果", "C38", 22),
        (car, "预测结果", "C5", 0),
        (car, "预测结果", "F24", "否"),
        (battery, "表1_动力电池装车量", "B4", "装车量kWh"),
        (battery, "表1_动力电池装车量", "B57", 1),
        (battery, "表3_车辆类型结构", "C57", 46.7),
        (battery, "表4_平均容量完整版", "H57", 0.98),
        (battery, "表3_车辆类型结构", "G57", "PHEV含增程"),
    ]:
        res = api.post(
            "/api/datasets/upload",
            files={"file": (p.name, _revision(p, sheet, key, value))},
        )
        assert res.status_code == 400, res.text[:260]
    assert not ok(api.get("/api/datasets"))["items"]


def test_reviewed_revision_separate_from_builtin_and_cannot_override(api):
    p = next(RESEARCH_DIR.glob("零跑*.xlsx"))
    data = _revision(p, "预测结果", "D38", 1)
    upload = ok(api.post("/api/datasets/upload", files={"file": (p.name, data)}))
    assert len(books(api)) == 5
    ok(api.patch(f"/api/admin/datasets/{upload['id']}/review", json={"decision": "approve"}))
    revisions = [b for b in books(api) if b.get("vehicle") == "零跑C11"]
    assert len(revisions) == 2
    changed = next(b for b in revisions if not b["builtin"])
    assert changed["archive_id"] == upload["id"]
    new = post_book(api, changed)
    old = post_book(api, next(b for b in revisions if b["builtin"]))
    assert new["series"][33]["teacher_one"] == 1 != old["series"][33]["teacher_one"]
    assert new["series"][33]["stage_one"] == old["series"][33]["stage_one"]


def test_rolling_origin_steps_and_holdouts(api):
    for b in books(api):
        if b["kind"] != "rolling":
            continue
        data = post_book(api, b)
        assert not data["id"] and data["as_of"] == "2026-09"
        points = data["details"]
        assert len(points) == 114
        assert all(p["origin"] < p["month"] <= "2026-09" for p in points)
        assert [len({p["origin"] for p in points if p["horizon"] == h}) for h in (1, 3, 6)] == [
            15,
            13,
            10,
        ]
        assert [p["source"] for p in data["series"][-6:]] == [
            "项目实绩",
            "外部核验",
        ] + ["待发布"] * 4
        assert all(p["count"] == 2 for p in data["later"])
        november = data["checks"][-5]
        assert (
            november["published"] == "2026-12-18"
            and november["reconstructed"] == november["year_total"]
        )
        assert len(data["reference"]) == 3
        first = points[0]
        assert first[STAGES[1]] == data["series"][6]["actual"]
        if b["vehicle"] == "零跑C11":
            assert any(e.get("published") == "2026-06-16" for e in data["events"])
            zero = post_book(api, b, gate=0)
            assert all(p[STAGES[-1]] == p[STAGES[-2]] for p in zero["details"])
            assert zero["series"][-1]["stage_one"] == data["series"][-1]["stage_one"]
    assert not ok(api.get("/api/forecast-runs"))["items"]


def test_unavailable_features_and_zeros():
    e = dict(available="2026-08", month="2026-05", kind="review_signal", value=1)
    assert not any(_features([e], "2026-07", "2026-09"))
    assert not any(_features([e], "2026-08", "2026-08"))
    assert sum(_features([e], "2026-08", "2026-09")) == 1
    vals = score([{"actual": 0, "pred": 0, "scale": 0}, {"actual": None, "pred": 999}], "pred")
    assert vals["count"] == 1 and vals["smape"] == 0
    assert vals["mase"] is vals["wape"] is vals["composite"] is None


def test_battery_scope_and_scenario(api):
    b = next(x for x in books(api) if x["kind"] == "battery")
    assert (
        b["verified"] == 59 and b["count"] == 53 and b["gaps"] == 17 and b["full_structure"] == 35
    )
    assert all(r["industry"].get("auto") for r in b["months"])
    assert sum("industry_structure" in r for r in b["months"]) == 11
    assert any(r["issues"] and r["month"] == "2024-04" for r in b["months"])
    may = b["months"][-7]
    assert _scenario(may["structure"], may["capacity"], 0) == pytest.approx(64.83954)
    assert _scenario({"phev": 3, "bev": 7}, may["capacity"], 0) is None
    res = post_book(api, b, cutoff="2026-05", change=10, horizon=6)
    assert res["series"][-1]["passenger_gwh"] == pytest.approx(1.1 * 64.83954)
    assert all(p["month"] <= "2026-05" for p in res["details"])
    assert res["later"][0]["wape"] == pytest.approx(0.2011111111)
    assert len(res["vehicles"]) == 4 and all(0 < x["low"] < x["high"] for x in res["vehicles"])
    assert all(c["start"] <= x["month"] for x in res["vehicles"] for c in x["configs"])
    limited = post_book(api, b, information_date="2026-12-14")
    assert limited["as_of"] == "2026-10" and limited["series"][-6]["actual"] is not None
    assert post_book(api, b, information_date="2026-12-15")["as_of"] == "2026-11"
    recent = post_book(api, b, horizon=12)
    assert recent["as_of"] == "2026-11" and recent["parameters"]["capacity_basis"] == "2026-05"
    assert not any(r["count"] for r in recent["later"])
    for kw in (
        dict(horizon=13),
        dict(cutoff="2024-02"),
        dict(change=-101),
        dict(cutoff="2027-01"),
    ):
        assert api.post("/api/research/battery", json=dict(book=b["key"], **kw)).status_code == 422


def test_release_integrity_and_collect_retry(api, monkeypatch):
    url = "/api/research/"
    before = ok(api.get("/api/versions"))
    rid = ok(api.post(url + "sync"))["release_id"]
    assert not ok(api.post(url + "sync"))["inserted"]
    with update_center.LOCK:
        assert api.post(url + "sync").status_code == 409
    with db_conn() as conn:
        conn.execute("UPDATE research_releases SET payload='{}' WHERE id=?", (rid,))
    assert api.get(url + "overview?release_id=" + str(rid)).status_code == 409

    def failing(*args):
        raise ValueError("未发布")

    monkeypatch.setattr(research_collection, "collect_month", failing)
    params = {
        "month": "2026-05",
        "domain": "battery",
        "url": "https://www.ne-time.cn/web/article/40018",
    }
    assert api.post(url + "collect", json=params).status_code == 409
    with db_conn() as conn:
        failed = conn.execute(
            "SELECT id FROM ev_runs WHERE kind='research_fetch' AND state='失败'"
        ).fetchone()[0]

    def mismatch(domain, month, url):
        return [
            dict(
                domain=domain,
                month=month,
                urls=[url],
                values=dict(total=72.9, lfp=59, ncm=13),
            )
        ]

    monkeypatch.setattr(research_collection, "collect_month", mismatch)
    new = ok(api.post(f"/api/update-center/tasks/{failed}/retry"))
    assert new["retried_from"] == failed and new["release_id"] != rid
    with db_conn() as conn:
        child = conn.execute(
            "SELECT parent_task_id,trigger_source,domain,month,url FROM ev_runs "
            "JOIN research_sources ON task_id=ev_runs.id WHERE ev_runs.id=?",
            (new["id"],),
        ).fetchone()
    assert tuple(child) == (failed, "retry", params["domain"], params["month"], params["url"])
    b = next(x for x in books(api) if x["kind"] == "battery")
    assert (
        api.post(
            url + "battery",
            json=dict(book=b["key"], cutoff="2026-05", release_id=new["release_id"]),
        ).status_code
        == 409
    )
    safe = post_book(api, b, release_id=new["release_id"])
    assert safe["as_of"] == "2026-04" and safe["series"][-6]["actual"] is None
    assert before == ok(api.get("/api/versions"))


@pytest.mark.parametrize(
    "content,expected",
    [
        ("车型,月份,销量\n", (None, None, None, 0)),
        (
            "车型,月份,销量\n车系甲,2020-01,100\n车系乙,2020-01,   ",
            (pytest.approx(500 / 6), 1, 0, 2),
        ),
    ],
)
def test_archive_assessment_requires_readable_observations(api, content, expected):
    row = ok(api.post("/api/datasets/upload", files={"file": ("records.csv", content.encode())}))

    def report():
        quality = ok(api.get(f"/api/datasets/{row['id']}"))["quality_report"]
        return tuple(
            quality[k]
            for k in ("non_null_rate", "missing_cells", "duplicate_rows", "sample_rows_checked")
        )

    assert report() == expected
    upload = next(config.UPLOAD_DIR.glob("*.csv"))
    upload.write_bytes(b"")
    assert report() == (None, None, None, 0)
    upload.unlink()
    assert report() == (None, None, None, 0)


@pytest.mark.parametrize("kind", ["rolling", "battery"])
def test_published_research_exports_preserve_measurements_and_separate_inputs(api, kind):
    viewer, _ = login("lab_viewer")
    book = next(b for b in books(api) if b["kind"] == kind)
    experiment = post_book(api, book, save=True)
    url = f"/api/forecast-runs/{experiment['id']}"
    saved = ok(api.get(url))
    ok(api.patch(f"/api/admin/forecast-runs/{experiment['id']}/publish", json={"published": True}))
    original = saved["result"]["research"]
    for field in ("details", "series", "scores", "later", "metrics"):
        assert original[field] == experiment[field]
    analyst_md = api.get(url + "/report.md").raise_for_status().content.decode("utf-8-sig")
    viewer_md = viewer.get(url + "/report.md").raise_for_status().content.decode("utf-8-sig")
    assert viewer_md == analyst_md.split("\n<details>\n<summary>实验复现信息</summary>")[0]
    assert saved["config"]["input_digest"] in analyst_md
    assert str(original["details"][0]["actual"]) in viewer_md

    def read(client):
        return openpyxl.load_workbook(
            io.BytesIO(client.get(url + "/export.xlsx").raise_for_status().content)
        )

    public, full = read(viewer), read(api)
    raw = "".join(str(row[1]) for row in list(full["完整快照"].values)[1:])
    assert json.loads(raw) == saved["result"]
    assert set(public.sheetnames) == set(full.sheetnames) - {"完整快照", "实验复现信息"}
    for sheet in public:
        assert list(sheet.values) == list(full[sheet.title].values)
    assert public["逐项明细"].max_row == len(original["details"]) + 1
    assert public["模型评分"].max_row == len(original["scores"]) + 1
    assert public["月度序列"].max_row == len(original["series"]) + 1
    if kind == "battery":
        assert (
            public["车系配置"].max_row == sum(len(v["configs"]) for v in original["vehicles"]) + 1
        )
    else:
        assert public["对照模型指标"].max_row == len(original["reference"]) + 1
        assert public["外部特征"].max_row == len(original["events"]) + 1
        assert public["逐月对账"].max_row == len(original["checks"]) + 1
    text = viewer_md + "".join(str(list(ws.values)) for ws in public)
    assert not re.search(
        r"教师|阶段[一二]|_digest|teacher_|stage_|_kwh|price_level_|ME_Bias|MASE_seasonal|[0-9a-f]{64}|\.xlsx",
        text,
    )
    child = ok(api.post(url + "/rerun"))
    repeated = ok(api.get(f"/api/forecast-runs/{child['id']}"))
    assert saved["config"]["input_digest"] == repeated["config"]["input_digest"]
    assert repeated["result"]["research"] == original


@pytest.mark.parametrize("kind", ["rolling", "battery"])
def test_version_change_after_preview_prevents_saving_another_sample(api, kind):
    overview = ok(api.get("/api/research/overview"))
    book = next(b for b in overview["books"] if b["kind"] == kind)
    payload = dict(
        book=book["key"],
        expected_digest=overview["version_digest"],
        expected_supplement=overview["digest"],
    )
    path = "/api/research/" + kind
    preview = ok(api.post(path, json=payload))
    assert preview["version_digest"] == overview["version_digest"]
    stale = api.post(path, json={**payload, "save": True}, headers={"X-NEV-Version": "baseline"})
    assert stale.status_code == 409 and "已变化" in stale.json()["detail"]
    stale = api.post(path, json={**payload, "save": True, "expected_supplement": "a" * 64})
    assert stale.status_code == 409
    assert not ok(api.get("/api/forecast-runs"))["items"]


def test_scenario_dates_gate_capacity_independently_and_replay(api):
    book = next(b for b in books(api) if b["kind"] == "battery")
    october = next(m for m in book["months"] if m["month"] == "2025-10")
    assert october["available"] == "2025-11-12"
    assert october["scenario_available"] == "2025-11-30"
    before = post_book(api, book, information_date="2025-11-12", save=True)
    after = post_book(api, book, information_date="2025-11-30")
    assert before["as_of"] == after["as_of"] == "2025-10"
    assert before["parameters"]["capacity_basis"] == "2025-09"
    assert after["parameters"]["capacity_basis"] == "2025-10"
    assert before["series"][-7]["basis"] is None and before["series"][-7]["passenger_gwh"] is None
    assert after["series"][-7]["basis"] == "2025-10"
    assert all(p["basis"] == "2025-09" for p in before["series"][-6:])
    assert [p["forecast"] for p in before["series"]] == [p["forecast"] for p in after["series"]]
    assert before["scores"] == after["scores"]
    run = ok(api.post(f"/api/forecast-runs/{before['id']}/rerun"))
    child = ok(api.get(f"/api/forecast-runs/{run['id']}"))["result"]["research"]
    assert child["parameters"] == before["parameters"] and child["series"] == before["series"]


def test_late_passenger_release_delays_entire_scenario_even_after_capacity_is_available():
    from backend.domain.research import usable_scenario
    from backend.services.research_assets import battery_months

    month = "2026-01"
    book = dict(
        rows=[
            dict(
                month=month,
                battery=dict(values=dict(total=7)),
                capacity=dict(values=dict(bev_kwh=40, phev_kwh=20, erev_kwh=30)),
            )
        ]
    )
    split = dict(
        month=month, domain="structure", published="2026-03-08", values=dict(bev=2, phev=3, erev=1)
    )
    (row,) = battery_months(book, [split])
    assert row["available"] == "2026-02-28" and row["scenario_available"] == "2026-03-08"
    assert not usable_scenario(row, "2026-03-07")
    assert usable_scenario(row, "2026-03-08")
    # 旧输入没有分项日期，回放保留已归档的计算口径。
    row.pop("scenario_available")
    assert usable_scenario(row, "2026-03-07")
