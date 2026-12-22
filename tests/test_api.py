import uuid

import pytest
from fastapi.testclient import TestClient

from backend import main, update_center

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def isolated_local_db(tmp_path, monkeypatch):
    import shutil

    # 种子库在导入应用时从零建成。每个测试使用独立副本，避免跨测试共享写入。
    shutil.copyfile(main.DB_FILE, tmp_path / "test.db")
    for k in ("EXTENDED", "APPROVED_SPEC_COUNT", "SPEC_REV"):
        monkeypatch.setattr(main, k, getattr(main, k))
    monkeypatch.setattr(main, "DB_FILE", tmp_path / "test.db")
    monkeypatch.setattr(main, "UPLOAD_DIR", tmp_path / "uploads")
    main.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    yield
    (tmp_path / "test.db").unlink(missing_ok=True)


def register_login(role_hint=""):
    username = "u_" + uuid.uuid4().hex[:10]
    password = "TestPass123"
    reg = client.post(
        "/api/auth/register", json={"username": username, "password": password}
    )
    assert reg.status_code == 200
    login = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert login.status_code == 200
    return login.json()["user"], {"Authorization": "Bearer " + login.json()["token"]}


def test_health():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["months"] == 137


def test_nev_filter_overview():
    r = client.get("/api/overview", params={"energy_type": "新能源汽车"})
    assert r.status_code == 200
    assert r.json()["total_sales"] > 0


def test_monthly_series():
    r = client.get("/api/monthly", params={"energy_type": "新能源汽车"})
    assert r.status_code == 200
    assert len(r.json()["labels"]) >= 100
    assert r.json()["labels"] == sorted(r.json()["labels"])


def test_first_account_admin_second_account_viewer():
    first, _ = register_login()
    second, _ = register_login()
    assert first["role"] == "admin"
    assert second["role"] == "viewer"


def test_admin_can_assign_viewer_and_deactivate_user():
    admin, admin_h = register_login()
    analyst, _ = register_login()
    users = client.get("/api/admin/users", headers=admin_h)
    assert users.status_code == 200
    target = next(
        x for x in users.json()["items"] if x["username"] == analyst["username"]
    )
    changed = client.patch(
        f"/api/admin/users/{target['id']}", headers=admin_h, json={"role": "viewer"}
    )
    assert changed.status_code == 200
    assert changed.json()["role"] == "viewer"
    deactivated = client.patch(
        f"/api/admin/users/{target['id']}", headers=admin_h, json={"is_active": False}
    )
    assert deactivated.status_code == 200


def test_non_admin_cannot_manage_users_or_review_datasets():
    admin, admin_h = register_login()
    analyst, analyst_h = register_login()
    users = client.get("/api/admin/users", headers=admin_h).json()["items"]
    target = next(x for x in users if x["username"] == analyst["username"])
    client.patch(
        f"/api/admin/users/{target['id']}", headers=admin_h, json={"role": "analyst"}
    )
    analyst_login = client.post(
        "/api/auth/login",
        json={"username": analyst["username"], "password": "TestPass123"},
    )
    analyst_h = {"Authorization": "Bearer " + analyst_login.json()["token"]}
    assert client.get("/api/admin/users", headers=analyst_h).status_code == 403
    upload = client.post(
        "/api/datasets/upload",
        headers=analyst_h,
        files={"file": ("tiny.csv", b"a,b\n1,2\n", "text/csv")},
    )
    assert upload.status_code == 200
    dataset_id = upload.json()["id"]
    assert (
        client.patch(
            f"/api/admin/datasets/{dataset_id}/review",
            headers=analyst_h,
            json={"decision": "approve"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/admin/datasets/{dataset_id}/review",
            headers=admin_h,
            json={"decision": "approve"},
        ).status_code
        == 200
    )
    assert (
        client.delete(f"/api/datasets/{dataset_id}", headers=analyst_h).status_code
        == 403
    )
    assert (
        client.delete(f"/api/datasets/{dataset_id}", headers=admin_h).status_code == 200
    )


def test_viewer_cannot_upload_forecast_or_compare():
    admin, admin_h = register_login()
    analyst, analyst_h = register_login()
    users = client.get("/api/admin/users", headers=admin_h).json()["items"]
    analyst_row = next(x for x in users if x["username"] == analyst["username"])
    assert (
        client.patch(
            f"/api/admin/users/{analyst_row['id']}",
            headers=admin_h,
            json={"role": "viewer"},
        ).status_code
        == 200
    )
    # Re-login to obtain a session after role update; role is read from the DB per request.
    viewer_login = client.post(
        "/api/auth/login",
        json={"username": analyst["username"], "password": "TestPass123"},
    )
    viewer_h = {"Authorization": "Bearer " + viewer_login.json()["token"]}
    assert (
        client.get(
            "/api/compare", params={"vehicle": "唐新能源"}, headers=viewer_h
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/datasets/upload",
            headers=viewer_h,
            files={"file": ("x.csv", b"a\n1\n", "text/csv")},
        ).status_code
        == 403
    )


def test_analyst_can_compare_save_and_admin_can_publish_for_viewer():
    admin, admin_h = register_login()
    analyst, analyst_h = register_login()
    users = client.get("/api/admin/users", headers=admin_h).json()["items"]
    analyst_row = next(x for x in users if x["username"] == analyst["username"])
    client.patch(
        f"/api/admin/users/{analyst_row['id']}",
        headers=admin_h,
        json={"role": "analyst"},
    )
    analyst_login = client.post(
        "/api/auth/login",
        json={"username": analyst["username"], "password": "TestPass123"},
    )
    analyst_h = {"Authorization": "Bearer " + analyst_login.json()["token"]}
    comp = client.get(
        "/api/compare",
        params={"vehicle": "唐新能源", "horizon": 3, "energy_type": "新能源汽车"},
        headers=analyst_h,
    )
    assert comp.status_code == 200
    payload = comp.json()
    best = next(
        x for x in payload["results"] if x["algorithm"] == payload["best_by_rmse"]
    )
    saved = client.post(
        "/api/forecast-runs",
        headers=analyst_h,
        json={
            "vehicle": payload["vehicle"],
            "horizon": 3,
            "algorithm": best["algorithm"],
            "metrics": best,
        },
    )
    assert saved.status_code == 200
    rid = saved.json()["id"]
    assert (
        client.patch(
            f"/api/admin/forecast-runs/{rid}/publish",
            headers=admin_h,
            json={"published": True},
        ).status_code
        == 200
    )
    viewer, viewer_h = register_login()
    # Third account defaults to viewer; administrator role assignment is explicitly tested above.
    users = client.get("/api/admin/users", headers=admin_h).json()["items"]
    viewer_row = next(x for x in users if x["username"] == viewer["username"])
    assert (
        client.patch(
            f"/api/admin/users/{viewer_row['id']}",
            headers=admin_h,
            json={"role": "viewer"},
        ).status_code
        == 200
    )
    public_runs = client.get("/api/forecast-runs", headers=viewer_h)
    assert public_runs.status_code == 200
    assert len(public_runs.json()["items"]) == 1
    assert "result" in public_runs.json()["items"][0]


def test_experiment_export_requires_login():
    r = client.get(
        "/api/experiment/export.xlsx", params={"vehicle": "唐新能源", "horizon": 3}
    )
    assert r.status_code == 401


def test_last_enabled_admin_cannot_be_demoted_or_disabled():
    admin, admin_h = register_login()
    users = client.get("/api/admin/users", headers=admin_h).json()["items"]
    admin_row = next(x for x in users if x["username"] == admin["username"])
    demote = client.patch(
        f"/api/admin/users/{admin_row['id']}", headers=admin_h, json={"role": "viewer"}
    )
    assert demote.status_code == 400
    disable = client.patch(
        f"/api/admin/users/{admin_row['id']}",
        headers=admin_h,
        json={"is_active": False},
    )
    assert disable.status_code == 400


def test_disabled_account_cannot_login():
    admin, admin_h = register_login()
    user, _ = register_login()
    rows = client.get("/api/admin/users", headers=admin_h).json()["items"]
    target = next(x for x in rows if x["username"] == user["username"])
    assert (
        client.patch(
            f"/api/admin/users/{target['id']}",
            headers=admin_h,
            json={"is_active": False},
        ).status_code
        == 200
    )
    login = client.post(
        "/api/auth/login",
        json={"username": user["username"], "password": "TestPass123"},
    )
    assert login.status_code == 403


def test_gate_and_role_boundaries():
    _, admin = register_login()
    _, viewer = register_login()
    assert client.get("/api/update-center/summary", headers=viewer).status_code == 403
    for path in [
        "/api/update-center/compare.csv",
        "/api/update-center/snapshots/1",
        "/api/experiment/report.md?vehicle=Model%20Y",
        "/api/experiment/export.xlsx?vehicle=Model%20Y",
        "/api/forecast?vehicle=Model%20Y",
    ]:
        assert client.get(path, headers=viewer).status_code == 403
    assert (
        client.post("/api/update-center/run/verify", headers=viewer).status_code == 403
    )
    assert client.post("/api/update-center/run/bad", headers=admin).status_code == 400
    d = client.get("/api/update-center/summary", headers=admin).json()
    g = d["gate"]
    assert g["sales_pass"] and not g["exact_pass"] and not g["passed"]
    assert (g["sales_equal"], g["model_equal"], g["core_equal"], g["all_equal"]) == (
        609,
        594,
        586,
        525,
    )
    for mode, n in [("model", 625), ("rank", 610)]:
        csv = client.get("/api/update-center/compare.csv?mode=" + mode, headers=admin)
        assert len(csv.content.decode("utf-8-sig").splitlines()) == n


def test_automatic_sales_chain_and_restart():
    _, admin = register_login()
    data = client.get("/api/update-center/summary", headers=admin).json()
    assert data["policy"] == "自动校验入库"
    assert {s["month"] for s in data["items"] if s["state"] == "已入库"} == {
        f"2026-{i:02d}" for i in range(6, 11)
    }
    assert all(s["state"] != "待审核" for s in data["items"])
    assert client.get("/api/health").json()["months"] == 137
    v = {"X-NEV-Version": "extended"}
    assert client.get("/api/health", headers=v).json()["months"] == 142
    assert client.get("/api/overview", headers=v).json()["latest_sales"] == 1647263
    assert client.get("/api/overview").json()["latest_sales"] == 1522225
    update_center.init_update_db()
    assert len(
        client.get("/api/update-center/summary", headers=admin).json()["items"]
    ) == len(data["items"])
    assert client.get("/api/health", headers=v).json()["sales_rows"] == 71717


def test_live_job_auto_applies_and_does_not_overwrite(monkeypatch):
    from backend.audit import BUNDLE, load_json

    with main.db_conn() as c:
        c.execute("DELETE FROM ev_snapshots WHERE month='2026-10' AND state='已入库'")
        # 保留一份十月对照作双月校验
        ref = update_center.add_snapshot(
            c, load_json(BUNDLE / "2026-10.json"), "对照", verification=True
        )
        c.execute("UPDATE ev_config SET october=?", (ref,))
        idx = c.execute("INSERT INTO ev_runs(state) VALUES('运行中')").lastrowid

    def replay(month, cb):
        return load_json(BUNDLE / (month + ".json"))

    monkeypatch.setattr(update_center, "collect", replay)
    state, msg = update_center.sales_job(idx, "next", "测试")
    assert state == "暂无数据" and "629" in msg
    with main.db_conn() as c:
        assert update_center.next_month(c) == "2026-11"
        update_center.add_snapshot(c, replay("2026-10", None), "重复")
        assert update_center.ingest_months(c) == 0
        assert (
            c.execute(
                "SELECT COUNT(*) FROM ev_snapshots WHERE month='2026-10' AND state='已入库'"
            ).fetchone()[0]
            == 1
        )
        assert (
            c.execute("SELECT state FROM ev_snapshots WHERE origin='重复'").fetchone()[
                0
            ]
            == "异常隔离"
        )
    assert len(main.EXTENDED) == 71717


def test_corrupt_month_is_not_applied(monkeypatch):
    from backend.audit import BUNDLE, load_json

    def bad(month, cb):
        data = load_json(BUNDLE / "2026-10.json")
        data["month"] = month
        return data

    monkeypatch.setattr(update_center, "collect", bad)
    with main.db_conn() as c:
        idx = c.execute("INSERT INTO ev_runs(state) VALUES('运行中')").lastrowid
    assert update_center.sales_job(idx, "next", "测试")[0] == "失败"
    assert len(main.EXTENDED) == 71717
    with main.db_conn() as c:
        assert update_center.next_month(c) == "2026-11"


def test_scheduler_and_failure(monkeypatch):
    _, admin = register_login()

    def config(h):
        return client.patch(
            "/api/update-center/schedule",
            headers=admin,
            json=dict(hours=h, enabled=True),
        )

    assert config(0).status_code == 400
    assert config(24).status_code == 200
    actions = []
    monkeypatch.setattr(update_center, "start", lambda *a: actions.append(a))
    monkeypatch.setattr(update_center, "next_month", lambda *a: "2026-06")
    with main.db_conn() as c:
        c.execute("UPDATE ev_config SET next_run=0")
    update_center.tick()
    update_center.tick()
    assert actions == [("both", "定时任务")]

    def fail(month, report):
        raise RuntimeError("test failure")

    monkeypatch.setattr(update_center, "collect", fail)
    with main.db_conn() as c:
        idx = c.execute("INSERT INTO ev_runs(state) VALUES('运行中')").lastrowid
    assert update_center.LOCK.acquire(False)
    update_center.execute(idx, "verify", "检查")
    d = client.get("/api/update-center/summary", headers=admin).json()
    assert d["jobs"][0]["state"] == "失败" and d["gate"]["sales_pass"]
    assert len(main.EXTENDED) == 71717 and len(main.RAW_SALES) == 68641


def test_source_integrity():
    from backend.audit import BUNDLE, check_source, load_json

    for month in ["2026-10", "2026-05"]:
        data = load_json(BUNDLE / (month + ".json"))
        check_source(data, month)
        data["rows"][0][3] += 1
        with pytest.raises(ValueError):
            check_source(data, month)
    from backend.oweidata import parse_row

    with pytest.raises(ValueError):
        parse_row(["1", "星愿", "1", "吉利汽车", "0.00", "2026年6月"], "2026-05")


def test_all_live_files_and_extension():
    import csv
    import io

    from backend.audit import BUNDLE, check_source, load_json

    _, admin = register_login()
    status = client.get("/api/update-center/summary", headers=admin).json()
    for month in ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10"]:
        check_source(load_json(BUNDLE / (month + ".json")), month)
        item = next(x for x in status["items"] if x["month"] == month)
        assert item["state"] == "已入库" and item["reviewer"] == "系统自动校验"
    v = client.get("/api/versions").json()
    assert (
        v["baseline"] == "2026-05"
        and v["extended"] == "2026-10"
        and v["approved_specs"] == 13213
    )
    data = client.get("/api/update-center/history.csv", headers=admin)
    rows = list(csv.reader(io.StringIO(data.content.decode("utf-8-sig"))))
    assert len(rows) == 1 + 68641 + 3076 and rows[-1][:4] == [
        "2026-10",
        "629",
        "羿驰01",
        "1",
    ]
    assert (
        client.get("/api/overview", headers={"X-NEV-Version": "extended"}).json()[
            "latest_sales"
        ]
        == 1647263
    )
    assert client.get("/api/overview").json()["latest_sales"] == 1522225


def test_crawler_replay_real_pages():
    from backend.audit import BUNDLE, check_source, load_json
    from backend.oweidata import SITE, read_month

    # 使用真实快照回放网页翻页动作。独立的实测证据位于 evidence/live。
    class Element:
        def __init__(self, owner, name):
            self.owner, self.name = owner, name

        def locator(self, child):
            return Element(self.owner, self.name + " " + child)

        def wait_for(self, **kwargs):
            pass

        def input_value(self):
            return "2026" if self.name == "#selYear" else self.owner.month

        def select_option(self, value):
            self.owner.month = value

        def fill(self, value):
            self.owner.pending = int(value)

        def click(self):
            self.owner.page = self.owner.pending

        def all_inner_texts(self):
            return ["排名", "车型名称", "销售量(辆)", "厂商", "售价(万元)", "时间"]

        def count(self):
            return 0

        def inner_text(self):
            data = self.owner.data
            return {
                "#crkCur": str(self.owner.page),
                "#crkTotal": str(data["total"]),
                ".pg-info": f"共 {data['total']} 条 · 每页 20 条 · 共 {data['page_count']} 页",
            }[self.name]

        def evaluate_all(self, code):
            start = (self.owner.page - 1) * 20
            return [
                [str(r[1]), r[2], str(r[3]), r[4], r[5], "2026年" + self.owner.month]
                for r in self.owner.data["rows"][start : start + 20]
            ]

    class FakePage:
        url = SITE
        ok = True
        status = 200
        page = 1
        month = "10月"

        def on(self, *args):
            pass

        def set_default_timeout(self, *args):
            pass

        def locator(self, name):
            return Element(self, name)

        def goto(self, *args, **kwargs):
            return self

        def wait_for_timeout(self, n):
            pass

        def wait_for_function(self, *args, **kwargs):
            pass

        def expect_response(self, *args):
            return self

        def __enter__(self):
            self.value = self
            return self

        def __exit__(self, *args):
            pass

    for month in ["2026-10", "2026-05"]:
        page = FakePage()
        page.data = load_json(BUNDLE / (month + ".json"))
        out = dict(month=month, source=SITE, requests=[], pages=[], rows=[])
        read_month(page, out, lambda x: None, pause=0)
        check_source(out, month)
        assert out["rows"] == page.data["rows"]


def test_empty_result_is_not_a_zero_sale_or_network_failure(monkeypatch):
    from backend.audit import BUNDLE, load_json

    _, admin = register_login()

    def replay(month, report):
        return load_json(BUNDLE / "2026-11.json")

    def trigger():
        with main.db_conn() as c:
            idx = c.execute("INSERT INTO ev_runs(state) VALUES('运行中')").lastrowid
        assert update_center.LOCK.acquire(False)
        update_center.execute(idx, "next", "检查")
        return client.get("/api/update-center/summary", headers=admin).json()

    monkeypatch.setattr(update_center, "collect", replay)
    a = trigger()
    assert a["jobs"][0]["state"] == "暂无数据" and a["next_capture"] == "2026-11"
    assert a["versions"]["extended"] == "2026-10"
    assert len(trigger()["items"]) == len(a["items"])

    def unavailable(month, report):
        return dict(
            month=month, total=None, rows=[], pages=[], complete=False, error="网络错误"
        )

    monkeypatch.setattr(update_center, "collect", unavailable)
    b = trigger()
    assert b["jobs"][0]["state"] == "失败" and b["next_capture"] == "2026-11"
    assert b["gate"]["sales_pass"]


AH = "/api/update-center/autohome"


def test_actual_autohome_capture_and_original_csv():
    from collections import Counter

    from backend import param_data as params

    assert not hasattr(params, "audit_hash")
    assert not (params.BASE / "evidence/full/pairs.jsonl.gz").exists()
    assert (
        len(params.HEAD) == 1689 and sum(map(len, params.originals().values())) == 9851
    )
    pages = params.load_fixture("current")
    records = [r for pg in pages for r in params.project(pg)]
    assert (
        len(pages) == 159
        and len(records) == len({r["spec_id"] for r in records}) == 1445
    )
    assert Counter(params.classify(r)[0] for r in records) == {
        "新增候选": 1358,
        "主表同款": 61,
        "身份冲突": 26,
    }
    matches = [
        params.compare_row(r) for r in records if params.classify(r)[0] == "主表同款"
    ]
    assert sum(x["keys_equal"] == 7 for x in matches) == 61
    assert sum(x["diff"] == 0 for x in matches) == 41
    pages[0]["values"][0][1] = "数据被改动"
    with pytest.raises(ValueError):
        list(params.project(pages[0]))


def test_autohome_history_and_price_semantics():
    from backend import param_data as p
    from backend import spec_center as sc

    hist = p.load_fixture("historical")[0]
    records = list(p.project(hist))
    checks = [p.compare_row(r) for r in records]
    assert [r["line"] for r in checks] == [5299, 5300, 5301]
    assert all(r["keys_equal"] == 7 for r in checks)
    assert [r["fields"]["最大功率(kW)"] for r in records] == ["220", "331", "357"]
    assert all(
        "经销商报价" not in r["fields"] and "二手价" in r["extra"]["参考价(元)"]
        for r in records
    )
    with pytest.raises(ValueError):
        sc.shape(hist)


def test_autohome_permissions_and_input():
    _, admin = register_login()
    _, viewer = register_login()
    for path in ["/search", "/pages/1", "/export"]:
        assert client.get(AH + path, headers=viewer).status_code == 403
    for method in ["specs", "both", "catalog", "sweep"]:
        assert (
            client.post("/api/update-center/run/" + method, headers=viewer).status_code
            == 403
        )
    assert client.patch(AH + "/review", json={}, headers=viewer).status_code in (
        404,
        405,
    )
    assert (
        client.post("/api/update-center/stop-sweep", headers=viewer).status_code == 403
    )
    for query in ["?sid=0", "?sid=foo", "?sid=http://example.com", "?limit=51"]:
        assert (
            client.post(
                "/api/update-center/run/specs" + query, headers=admin
            ).status_code
            == 400
        )
    assert (
        client.get(AH + "/search?q=5769", headers=admin).json()[0]["name"] == "Model Y"
    )


def test_auto_export_same_header():
    import csv, io
    from backend.param_data import read_clean, HEAD

    _, admin = register_login()
    d = client.get("/api/update-center/summary", headers=admin).json()["parameters"]
    assert (d["checked"], d["rows"], d["active"], d["issues"]) == (
        1462,
        13284,
        13213,
        71,
    )
    assert not any(r["status"] == "待审核" for r in d["items"])
    y = next(x for x in d["items"] if x["sid"] == "5769")
    assert y["status"] == "已入库"
    assert (
        len(client.get(AH + "/pages/" + str(y["id"]), headers=admin).json()["items"])
        == 4
    )
    merged = client.get(AH + "/export", headers=admin).content
    rows = csv.reader(io.StringIO(merged.decode("gb18030"), newline=""))
    for expected in read_clean():
        assert next(rows) == expected
    names = set()
    for row in rows:
        assert len(row) == len(HEAD) == 1689
        assert row[0] not in names
        names.add(row[0])
    assert len(names) == 13213
    assert (
        client.get("/api/health", headers={"X-NEV-Version": "extended"}).json()[
            "spec_rows"
        ]
        == 23064
    )


def test_active_has_only_eligible_records():
    from backend import spec_center as sc

    with main.db_conn() as c:
        assert all(sc.classify(x)[0] == "新增候选" for x in sc.active(c))
        assert c.execute("SELECT count(*) FROM ah_active").fetchone()[0] == 13213
        assert (
            c.execute("SELECT count(*) FROM ah_pages WHERE status='待审核'").fetchone()[
                0
            ]
            == 0
        )


def test_combined_fetch_succeeds_when_ranking_empty(monkeypatch):
    from backend import spec_center as sc
    from backend.audit import BUNDLE, load_json

    calls = []

    def mock_run(*args):
        calls.append(args[2:])
        return "无变化", "汽车之家已读 4 个配置"

    monkeypatch.setattr(sc, "run", mock_run)
    monkeypatch.setattr(
        update_center, "collect", lambda *args: load_json(BUNDLE / "2026-11.json")
    )
    with main.db_conn() as c:
        idx = c.execute("INSERT INTO ev_runs(state) VALUES('运行中')").lastrowid
    assert update_center.LOCK.acquire(False)
    update_center.execute(idx, "both", "测试")
    with main.db_conn() as c:
        job = c.execute("SELECT * FROM ev_runs WHERE id=?", (idx,)).fetchone()
    assert calls == [(None, 8, False)] and job["state"] == "已完成"
    assert "暂无数据" in job["message"] and "汽车之家已读" in job["message"]


def test_specs_unavailable_does_not_delete_old_page(monkeypatch):
    from contextlib import nullcontext

    from backend import spec_center as sc

    def failed(page, sid):
        raise ValueError("HTTP 503")

    monkeypatch.setattr(sc.ah, "session", lambda: nullcontext(None))
    monkeypatch.setattr(sc.ah, "fetch", failed)
    status, msg = sc.run("测试", lambda s: None, "5769")
    assert status == "失败" and "503" in msg
    with main.db_conn() as c:
        assert sc.summary(c)["rows"] == 13284
        import json

        pg = json.loads(
            c.execute(
                "SELECT body FROM ah_pages WHERE sid='5769' ORDER BY id DESC LIMIT 1"
            ).fetchone()[0]
        )
        assert sc.stage(c, sc.shape(pg), "重试") == 0
        assert sc.summary(c)["rows"] == 13284
        assert (
            c.execute("SELECT problem FROM ah_catalog WHERE sid='5769'").fetchone()[0]
            is None
        )


def test_rotation_skip_and_stop(monkeypatch):
    from contextlib import nullcontext
    from datetime import datetime, timedelta

    from backend import spec_center as sc

    with main.db_conn() as c:
        first = sc.plan(c, 8, None)
        assert len(first) == 8 and "5769" not in first
        c.execute("UPDATE ah_catalog SET checked=? WHERE sid=?", (sc.now(), first[0]))
        assert sc.plan(c, 8, None)[0] == first[1]
        assert first[0] not in sc.plan(
            c, None, None, datetime.now(sc.CST) - timedelta(days=1)
        )
        c.execute("UPDATE ah_meta SET synced=?", (sc.now(),))
    monkeypatch.setattr(sc.ah, "session", lambda: nullcontext(None))
    sc.STOP_SWEEP.set()
    try:
        assert sc.run("检查", lambda s: None, limit=None)[0] == "已停止"
    finally:
        sc.STOP_SWEEP.clear()


def test_energy_label_is_time_and_maker_gated():
    import pandas as pd

    data = pd.DataFrame(
        dict(
            base_name=["a"] * 4,
            maker=["厂甲", "厂甲", "厂乙", "厂甲"],
            month=pd.to_datetime(
                ["2026-06-01", "2026-07-01", "2026-07-01", "2026-08-01"]
            ),
            energy_type=["未匹配", "未匹配", "未匹配", "汽油"],
        )
    )
    from backend.energy import label

    data["vehicle"] = data.base_name
    specs = pd.DataFrame(
        [
            dict(
                base_name="a",
                spec_maker="厂甲",
                energy_type="汽油",
                launch_date="2026.08",
            )
        ]
    )
    updated = label(
        data,
        specs,
        [
            {
                "fields": {
                    "车型": "A 2026款 新版",
                    "厂商": "厂甲",
                    "能源类型": "纯电动",
                    "上市时间": "2026.07",
                }
            }
        ],
        main.resolve_energy,
        False,
    )
    assert list(updated.energy_type) == [
        "未匹配",
        "纯电动",
        "未匹配",
        "多种能源/待核验",
    ]
    assert list(data.energy_type) == ["未匹配", "未匹配", "未匹配", "汽油"]


def test_history_access_and_no_path_injection():
    from backend.full_api import ROUTE

    _, admin = register_login()
    _, other = register_login()
    for p in ("", "/clean", "/file/-1", "/file/0"):
        assert client.get(ROUTE + p, headers=other).status_code == 403
    for kind in ("full", "transfer"):
        assert (
            client.post("/api/update-center/run/" + kind, headers=other).status_code
            == 403
        )
    for idx in ("-2", "190"):
        assert client.get(ROUTE + "/file/" + idx, headers=admin).status_code == 404
    overview = client.get(ROUTE, headers=admin).json()
    assert overview["baseline"]["rows"] == len(main.SPECS)
    assert (
        client.get(ROUTE + "/clean", headers=admin).content
        == main.SPECS_FILE.read_bytes()
    )


def test_full_reconciliation():
    import json

    from backend.full_catalog import read
    from backend.history_audit import decision, state
    from backend.teacher_schema import BASE_DIR, HEAD

    d = json.loads((BASE_DIR / "facts.json").read_text(encoding="utf-8"))
    rows = read(BASE_DIR / "checks.json.gz")
    columns = read(BASE_DIR / "columns.json.gz")
    assert d["teacher"] == sum(d["coverage"].values()) == len(rows) == 10653
    assert d["touched"] == d["series"] >= 7225 and d["brand_visits"] == d["brands"]
    assert len(columns) == len(HEAD) == 1689
    assert all(sum(x[2:8]) == 10653 for x in columns)
    assert sum(d["all_ids"].values()) == d["directory_ids"]
    assert all(sum(x[8:14]) == 1689 for x in rows)
    assert (
        state(11, "-", "") == "B"
        and state(11, "0", "0") == "E"
        and state(11, "220", "331") == "D"
    )
    assert state(15, "4750×1921×1624", "4750*1921*1624") == "E"
    assert decision({"x": None, "y": None}) == ("多编号", None)
    assert d["clean"]["rows"] + d["clean"]["removed"] == 10653
    assert sum(d["clean"]["status"].values()) == 10653


def test_verified_master_cells_and_uniqueness():
    import csv

    from backend.param_data import HEAD, key, read_clean
    from backend.teacher_schema import BASE_DIR, EMPTY

    original = read_clean()
    assert next(original) == HEAD
    names = set()
    example = {}
    for row in original:
        assert len(row) == 1689
        assert row[0] not in EMPTY
        assert row[2] == ""
        assert key(row[0]) not in names
        names.add(key(row[0]))
        if row[0].startswith("Model Y 2024款"):
            example[row[0]] = (row[11], row[16])
    assert (main.SPECS.energy_type == "未注明").sum() == 11
    assert len(names) == len(main.SPECS) == 9851
    assert set(example.values()) == {("220", "5.9"), ("331", "5"), ("357", "3.7")}
    with (BASE_DIR / "清洗去向.csv").open(encoding="utf-8-sig", newline="") as f:
        records = list(csv.DictReader(f))
    ids = [r["配置编号"] for r in records if r["处理"] == "纳入主表"]
    assert len(records) == 10653 and len(ids) == len(names) == len(set(ids))


def test_full_task_stop_keeps_previous_report(tmp_path, monkeypatch):
    from backend import full_api as full

    monkeypatch.setattr(full, "STORE", tmp_path)
    full.sc.STOP_SWEEP.set()
    try:
        assert full.run_full("test", lambda s: None)[0] == "已停止"
        assert full.current() == full.BASE_DIR
    finally:
        full.sc.STOP_SWEEP.clear()


def test_baseline_timeline_and_evidence():
    quality = main.data_quality()
    assert (quality["sales_rows"], quality["energy_matched_rows"]) == (68641, 45681)
    for name, size, code in [
        ("星愿", 21, "69110"),
        ("小米SU7", 26, "59881"),
        ("Model Y", 64, "45735"),
    ]:
        series = main._series_for_vehicle(name, "新能源汽车")
        assert len(series) == size
        assert series.index[-1].strftime("%Y-%m") == "2026-05"
        rows = main.RAW_SALES[main.RAW_SALES.vehicle.eq(name)]
        assert rows.energy_note.str.contains(code).all()
    may = main.RAW_SALES[main.RAW_SALES.month == "2026-05"]
    assert len(may) == 609
    assert (~may.energy_type.isin(main.UNRESOLVED)).sum() == 490
    assert may.energy_type.isin(main.NEV_TYPES).sum() == 344


def test_before_launch_and_mixed_energy():
    import pandas as pd

    from backend.energy import label

    data = pd.DataFrame(
        {
            "vehicle": ["示例"] * 4,
            "maker": ["甲", "甲", "甲", "乙"],
            "month": pd.to_datetime(
                ["2022-01-01", "2022-02-01", "2022-03-01", "2022-04-01"]
            ),
        }
    )
    specs = pd.DataFrame(
        [
            dict(
                base_name="示例",
                spec_maker="甲",
                energy_type="纯电动",
                launch_date="2022.02",
            )
        ]
    )
    r = [
        {
            "fields": {
                "车型": "示例 2022款 A",
                "厂商": "甲",
                "能源类型": "汽油",
                "上市时间": "2022.03",
            }
        }
    ]
    assert label(data, specs, r, main.resolve_energy, False).energy_type.tolist() == [
        "未匹配",
        "纯电动",
        "多种能源/待核验",
        "未匹配",
    ]


def test_approved_parameters_recompute_existing_months(monkeypatch):
    from backend import spec_center as sc

    u = main.RAW_SALES[
        (main.RAW_SALES.energy_type == "未匹配") & (main.RAW_SALES.month == "2026-05")
    ].iloc[0]
    r = dict(
        fields={
            "车型": u.vehicle + " 2026款 测试",
            "厂商": u.maker,
            "能源类型": "纯电动",
            "上市时间": "2026.05",
        },
        spec_id="999999",
        fingerprint="test",
    )
    monkeypatch.setattr(sc, "active", lambda c: [r])
    update_center.reload_view()
    assert main.versions()["approved_specs"] == 1
    assert main.EXTENDED.at[u.name, "energy_type"] == "纯电动"
    assert main.RAW_SALES.at[u.name, "energy_type"] == "未匹配"
    assert main.EXTENDED.loc[main.EXTENDED.month < "2026-05", "energy_type"].equals(
        main.RAW_SALES.loc[main.RAW_SALES.month < "2026-05", "energy_type"]
    )


def test_monthly_sum_in_list_and_model():
    n = "大众ID.7 VIZZION"
    r = main.vehicles(n, "新能源汽车", 10)["items"][0]
    assert r["latest_month"] == "2026-05"
    assert r["latest_sales"] == main._series_for_vehicle(n, "新能源汽车").iloc[-1] == 1


def test_stale_series_has_backtest_only_and_validated_exports(monkeypatch):
    import io

    import numpy as np
    import openpyxl

    _, admin = register_login()
    opt = dict(vehicle="哪吒U", energy_type="新能源汽车", horizon=6)
    res = client.get("/api/forecast", params=opt, headers=admin)
    assert res.status_code == 409 and "2023-10" in res.json()["detail"]
    # 仅验证时间协议。真实八算法用 benchmark.py 和浏览器另跑。
    monkeypatch.setattr(
        main, "_predict_named", lambda values, steps, name, issues: np.ones(steps)
    )
    comp = client.get("/api/compare", params=opt, headers=admin).json()
    assert comp["mode"] == "历史回测" and not comp["forecast_labels"]
    assert all(not r["forecast"] and r["validation_forecast"] for r in comp["results"])
    payload = dict(
        **opt,
        comparison=comp,
        algorithm=comp["best_by_rmse"],
        metrics=comp["results"][0],
    )
    assert (
        client.post("/api/forecast-runs", json=payload, headers=admin).status_code
        == 200
    )
    comp["forecast_labels"] = ["2023-11"]
    assert (
        client.post("/api/forecast-runs", json=payload, headers=admin).status_code
        == 409
    )
    x = client.get("/api/experiment/export.xlsx", params=opt, headers=admin)
    book = openpyxl.load_workbook(io.BytesIO(x.content))
    assert (
        "回测明细" in book.sheetnames
        and "预测月份" not in book.sheetnames
        and "样本外推" not in book.sheetnames
    )
    assert book["实验条件"]["B2"].value == "历史回测"
    text = client.get(
        "/api/experiment/report.md", params=opt, headers=admin
    ).content.decode("utf-8-sig")
    assert (
        "无外推区间" in text
        and "2023-10" in text
        and "## 未来预测" not in text
        and "## 样本外推" not in text
    )
    assert book["销量与能源依据"].max_row == 32


def test_real_measurements_and_no_restore():
    import csv

    from backend.full_catalog import read
    from backend.param_data import read_clean
    from backend.teacher_schema import BASE_DIR, ROOT

    assert all(not x[6] for x in read(BASE_DIR / "checks.json.gz"))
    assert not (ROOT / "02_汽车之家参数核验.html").exists()
    with (BASE_DIR / "修正明细.csv").open(encoding="utf-8-sig") as fp:
        assert all("原值" not in x for x in next(csv.reader(fp)))
    r = next(r for r in read_clean() if r[0] == "Modern in 2023款 610km 尊享版")
    assert r[15] == "" and r[23] == "1538"


def test_config_cache_and_secondary_id(tmp_path):
    import gzip
    import hashlib

    from backend.year_capture import alternatives, digest, pending_page, save, url

    page = tmp_path / "spec_123.html.gz"

    def cache(**kw):
        d = dict(url=url("spec", "123"), **kw)
        d["sha256"] = digest(d)
        save(tmp_path, "spec_123", d)
        return pending_page(tmp_path, "spec", "123")

    assert cache(http=200, error="配置表不可读")
    rows = [("1", i, "A 2020款 B", "", "停售", "") for i in ("123", "124")]
    assert alternatives(rows, [("spec", "123")], tmp_path) == [("spec", "124")]
    assert cache(http=None, error="TimeoutError")
    assert not cache(http=429, error="HTTP 429")
    assert not cache(http=200, error="需验证")
    stamp = hashlib.sha256(b"page").hexdigest()
    assert cache(http=200, ids=["123"], html_sha256=stamp)
    page.write_bytes(gzip.compress(b"page"))
    assert not cache(http=200, ids=["123"], html_sha256=stamp)
    page.write_bytes(b"bad")
    assert cache(http=200, ids=["123"], html_sha256=stamp)


def test_transient_retry_and_no_retry_for_access_control(monkeypatch):
    import time

    from backend import oweidata as ow

    monkeypatch.setattr(time, "sleep", lambda s: None)
    seq = []

    def run(month, cb):
        err = seq.pop(0)
        out = dict(step="打开网页", pages=[], requests=[], error=err, complete=not err)
        cb(out)
        return out

    monkeypatch.setattr(ow, "_collect_once", run)
    seq.extend(["TimeoutError", None])
    snap = ow.collect("2026-05")
    assert snap["complete"] and len(snap["retries"]) == 1 and not seq
    for err in ("HTTP 403", "HTTP 429", "页面需要登录", "需要安全验证", "表头变化"):
        seq.append(err)
        assert ow.collect("2026-05")["error"] == err and not seq
    seq.extend(["TimeoutError"] * 3)
    assert ow.collect("2026-05")["error"] and len(seq) == 1


def test_report_quality_gate():
    import copy
    import json

    from backend.full_api import BASE_DIR, quality_gate

    before = json.loads((BASE_DIR / "facts.json").read_text(encoding="utf8"))
    assert not quality_gate(before, before["clean"], before)
    obj = copy.deepcopy(before)
    obj["stats"]["参数页异常"] = obj["stats"]["参数页"]
    obj["configs"] = 1
    obj["clean"]["metrics"]["cells"] = 1
    assert len(quality_gate(obj, obj["clean"], before)) >= 3


def test_all_five_auto_months_preserve_timeline():
    token = main.ACTIVE.set("extended")
    try:
        for n, count in [("星愿", 26), ("小米SU7", 31), ("Model Y", 69)]:
            s = main._series_for_vehicle(n, "新能源汽车")
            assert len(s) == count and main.time_scope(s)["as_of"] == "2026-10"
    finally:
        main.ACTIVE.reset(token)
    assert main.versions()["baseline"] == "2026-05"


def test_may_before_after_and_unchanged_history():
    import csv, io
    from backend.audit import teacher, history_rows
    from backend.may_reconcile import certificate, repair_history

    rows, moves = certificate()
    raw = history_rows()
    revised = repair_history(raw)
    assert len(raw) == len(revised) == 68678
    assert len([a for a, b in zip(raw, revised) if a != b]) == 23
    assert all(a == b for a, b in zip(raw, revised) if a[0] != "2026-05")
    assert teacher()[599][2:] == teacher()[602][2:]
    assert moves[606] == 603 and moves[601] == 608 and len(moves) == 8
    assert [rows[i - 1][2] for i in (600, 603, 607)] == [
        "大众ID.7 VIZZION",
        "星纪元 ET",
        "比亚迪e2",
    ]
    assert len({(r[2], r[4]) for r in rows}) == 609
    assert sum(r[3] for r in rows) == 1522225
    _, admin = register_login()
    data = client.get("/api/update-center/history.csv", headers=admin).content.decode(
        "utf-8-sig"
    )
    assert [r for r in csv.reader(io.StringIO(data)) if r[0] == "2026-05"] == [
        list(map(str, r)) for r in rows
    ]
    for frame in [main.RAW_SALES, main.EXTENDED]:
        part = frame[frame.month.eq("2026-05")].sort_values("rank")
        assert list(zip(part.vehicle, part.maker, part.sales, part.price_range)) == [
            (r[2], r[4], r[3], r[5]) for r in rows
        ]
        assert part[part.vehicle == "比亚迪e2"].sales.sum() == 1


def test_may_detail_download_and_roles():
    import csv, io

    _, admin = register_login()
    _, viewer = register_login()
    url = "/api/update-center/compare.csv?mode=release"
    assert client.get(url, headers=viewer).status_code == 403
    body = client.get(url, headers=admin).content
    rows = list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))
    from collections import Counter

    assert Counter(r["类别"] for r in rows) == {
        "仅售价": 61,
        "车型或厂商": 14,
        "同销量调序": 8,
        "重复与缺项": 1,
    }
    assert len({r["原排名"] for r in rows}) == 84


def test_independent_may_visible_columns():
    from backend.audit import BUNDLE, load_json, teacher
    from backend.may_reconcile import independent, EVIDENCE, certificate

    copy = load_json(EVIDENCE / "2026-05_独立复采.json")
    web = independent(copy)
    assert web == load_json(BUNDLE / "2026-05.json")["rows"]
    assert sum(x == y for x, y in zip(teacher(), web)) == 525
    final = certificate()[0]
    assert sum(list(x) == y for x, y in zip(final, web)) == 541
    assert all(list(x[:5]) == y[:5] for x, y in zip(final, web))
    assert final[1][5] == "26.35 - 31.35" and web[1][5] == "26.35 - 36.90"
    copy["display"][0]["price"][1] = "26.35 - 37.00"
    with pytest.raises(ValueError):
        independent(copy)


def test_tie_cannot_hide_repeated_models():
    from backend.audit import BUNDLE, load_json, teacher
    from backend.may_reconcile import same_allocation, prepare

    rows = load_json(BUNDLE / "2026-05.json")["rows"]
    assert same_allocation(rows)
    rows[-1][2:], rows[-2][2:] = rows[-2][2:], rows[-1][2:]
    assert same_allocation(rows)
    rows[-1][2:] = rows[-2][2:]
    assert not same_allocation(rows)
    with pytest.raises(ValueError):
        prepare(teacher(), rows)


def test_prior_alias_query_and_new_month_kept_distinct():
    m = main.ACTIVE.set("extended")
    try:
        assert main._series_for_vehicle("星纪元 ES", "新能源汽车").equals(
            main._series_for_vehicle("星途ES", "新能源汽车")
        )
        assert len(main._series_for_vehicle("星途ES", "新能源汽车")) == 35
        assert len(main._series_for_vehicle("AION i60", "新能源汽车")) == 12
        assert main._series_for_vehicle("魏牌 高山", None).iloc[-1] == 364
        assert main._series_for_vehicle("魏牌 高山新能源", None).iloc[-1] == 6103
        assert main._series_for_vehicle("比亚迪e2", None).loc["2026-05-01"] == 1
    finally:
        main.ACTIVE.reset(m)


def test_future_ties_detected_without_manual_review():
    from backend.audit import load_json, BUNDLE
    from backend.may_reconcile import boundary_duplicates

    snap = load_json(BUNDLE / "2026-09.json")
    assert boundary_duplicates(snap) == [(399, 401), (597, 601), (598, 602)]
    with main.db_conn() as c:
        c.execute("DELETE FROM ev_snapshots WHERE month='2026-09'")
        idx = update_center.add_snapshot(c, snap, "联网测试")
        assert update_center.ingest_months(c) == 0
        state, note = c.execute(
            "SELECT state,note FROM ev_snapshots WHERE id=?", (idx,)
        ).fetchone()
        assert state == "异常隔离" and "跨页重复" in note


def test_group_ledger_roles_and_records():
    import csv, io

    _, a = register_login()
    _, v = register_login()
    path = "/api/update-center/historical-groups.csv"
    assert client.get(path, headers=v).status_code == 403
    assert (
        client.get("/api/update-center/nev-history.csv", headers=v).status_code == 403
    )
    data = client.get(path, headers=a)
    assert data.status_code == 200
    rows = list(csv.reader(io.StringIO(data.content.decode("utf-8-sig"))))[1:]
    assert len(rows) == 53 and len(set(r[0] for r in rows)) == 36
    assert sum(int(r[14]) for r in rows if r[1] == "补齐车型") == 10342


def test_history_monitored_scopes():
    for mode, frame in [("baseline", main.RAW_SALES), ("extended", main.EXTENDED)]:
        t = main.ACTIVE.set(mode)
        try:
            assert main.data_quality()["multi_rank_groups"] == 0
            assert not frame.duplicated(["month", "vehicle", "maker"]).any()
            assert (frame.sales > 0).all()
            for _, part in frame.groupby("month"):
                assert part.sales.is_monotonic_decreasing
                assert list(part["rank"]) == list(range(1, len(part) + 1))
        finally:
            main.ACTIVE.reset(t)


def test_resolved_history_in_model_and_download():
    from backend.history_clean import baseline
    import io, csv

    _, a = register_login()
    data = client.get("/api/update-center/history.csv", headers=a)
    rows = list(csv.reader(io.StringIO(data.content.decode("utf-8-sig"))))[1:]
    assert rows[:68641] == [list(map(str, r)) for r in baseline()]
    assert len(rows) == 71717
    assert sum(int(r[3]) for r in rows) == 263221673
    nev = client.get("/api/update-center/nev-history.csv", headers=a)
    sample = list(csv.reader(io.StringIO(nev.content.decode("utf-8-sig"))))[1:]
    assert len(sample) == 17014 and all(
        len(r) == 7 and 0 < int(r[3]) < 100000 for r in sample
    )
    assert sample == [
        row
        for row, ok in zip(rows, main.EXTENDED.energy_type.isin(main.NEV_TYPES))
        if ok
    ]
    for month, car, n in [
        ("2019-06", "逸动DT", 3760),
        ("2020-03", "菱智M5EV", 65),
        ("2023-11", "奕泽IZOA", 350),
        ("2024-11", "沃尔沃C40", 2),
        ("2026-08", "领克20", 2),
        ("2026-09", "星瑞L PLUS", 296),
    ]:
        assert [int(r[3]) for r in rows if r[0] == month and r[2] == car] == [n]
        df = main.EXTENDED
        rec = df[df.month.eq(month) & df.vehicle.eq(car)]
        assert rec.sales.tolist() == [n] and "同销量组补齐" in rec.energy_note.iloc[0]


def test_distinct_codes_not_summed():
    df = main.EXTENDED
    for month, car, other, u, v in [
        ("2023-03", "红旗H5", "127847", 4150, 5293),
        ("2020-08", "秦新能源", "126122", 3029, 1484),
    ]:
        part = df[df.month.eq(month)]
        assert part.loc[part.vehicle.eq(car), "sales"].tolist() == [u]
        assert part.loc[
            part.vehicle.eq(car + "〔原表ID " + other + "〕"), "sales"
        ].tolist() == [v]


def test_wrong_snapshot_cannot_receive_old_repair():
    from backend.history_clean import clean_month
    from backend.audit import load_json, BUNDLE

    rows = load_json(BUNDLE / "2026-09.json")["rows"]
    saved = [r[:] for r in rows]
    assert len(clean_month(rows)) == 624 and rows == saved
    rows[-1][2] = "变动的车型"
    with pytest.raises(ValueError, match="原件已变"):
        clean_month(rows)


def test_duplicate_inside_page_and_invalid_volumes():
    from backend.history_clean import check_unique

    row = ["2027-02", 1, "车系A", 19, "厂商", "3 - 9", ""]
    for car, n in [("车系A", 18), ("车系a ", 19), ("", 1), ("车系B", 0), ("车系B", -2)]:
        with pytest.raises(ValueError):
            check_unique([row, ["2027-02", 2, car, n, "厂商", "", ""]])
    check_unique([row, ["2027-02", 2, "车系B", 19, "厂商", "", ""]])


def test_rebuild_all_groups_from_frozen_evidence(tmp_path):
    from audit_groups import build
    from backend.history_clean import PLAN_HASH, EVIDENCE
    from backend.oweidata import digest

    data = build(tmp_path)
    assert digest(data) == PLAN_HASH
    for f in (
        "53组核验明细.csv",
        "36个月取证清单.csv",
        "处理前后行号对照.csv",
        "未计入的无名行.csv",
        "历史高值观察.csv",
    ):
        assert (tmp_path / f).read_bytes() == (EVIDENCE / f).read_bytes()


def test_release_input_and_evidence_completeness():
    from backend.audit import load_json
    from backend.history_clean import EVIDENCE

    snaps = [load_json(p) for p in EVIDENCE.glob("????-??.json")]
    assert len(snaps) == 36
    assert sum(s["state"] == "已读" for s in snaps) == 5
    assert sum(s["state"] == "年份受限" and not s["pages"] for s in snaps) == 31
    assert len(list(EVIDENCE.glob("car*/????-??.json"))) == 25
    import csv

    with (EVIDENCE / "未计入的无名行.csv").open(encoding="utf-8-sig") as fp:
        dropped = list(csv.reader(fp))[1:]
    assert len(dropped) == 26 and sum(int(r[3]) for r in dropped) == 2135


def test_high_rebuild_evidence(tmp_path):
    from audit_high import build
    from backend.high_sales import DIR, EXPECTED
    from backend.audit import load_json
    from backend.oweidata import digest

    build(tmp_path)
    assert digest(load_json(tmp_path / "decisions.json")) == EXPECTED
    for name in (
        "45条高值核验.csv",
        "六车型逐月核验.csv",
        "全部销量复核明细.csv",
        "江南TT核验.csv",
        "月度变动.csv",
        "重排位置.csv",
        "decisions.json",
    ):
        assert (tmp_path / name).read_bytes() == (DIR / name).read_bytes()
    assert (tmp_path / "历史销量_45条高值核验.html").read_bytes() == (
        DIR.parents[1] / "历史销量_45条高值核验.html"
    ).read_bytes()


def test_high_exports():
    from backend.high_sales import DIR

    _, admin = register_login()
    _, visitor = register_login()
    for path, filename in [
        ("high-sales", "45条高值核验.csv"),
        ("six-models", "六车型逐月核验.csv"),
        ("audited-sales", "全部销量复核明细.csv"),
    ]:
        url = "/api/update-center/" + path + ".csv"
        assert client.get(url, headers=visitor).status_code == 403
        assert client.get(url, headers=admin).content == (DIR / filename).read_bytes()


def test_high_targets_cover_originals():
    from backend.high_sales import DIR
    from backend.history_clean import EVIDENCE
    from collections import Counter
    import csv

    def read(f):
        with f.open(encoding="utf-8-sig") as fp:
            return list(csv.reader(fp))[1:]

    raw = read(EVIDENCE / "历史高值观察.csv")
    records = read(DIR / "45条高值核验.csv")
    assert sorted((r[0], r[1], r[2], r[3], r[4], r[6]) for r in raw) == sorted(
        (r[1], r[5], r[2], r[6], r[3], r[4]) for r in records
    )
    assert len(records) == 45 and len({r[1] for r in records}) == 22
    assert Counter(r[7] for r in records) == {"修正": 37, "剔除": 8}
    assert all(len(set(r[13].split(" | "))) >= 2 for r in records)
    assert {r[2] for r in records if r[7] == "剔除"} == {"奥丁"}
    assert sum(int(r[8]) for r in records if r[8]) == 264296


def test_every_checked_sale_and_exclusion():
    from backend.high_sales import DIR
    import csv

    with (DIR / "全部销量复核明细.csv").open(encoding="utf-8-sig") as fp:
        records = list(csv.reader(fp))[1:]
    assert len(records) == 143
    for frame in (main.RAW_SALES, main.EXTENDED):
        obs = {
            (r.month.strftime("%Y-%m"), r.vehicle, r.maker): (
                r.sales,
                r.rank,
                r.energy_note,
            )
            for r in frame[frame.month.dt.year <= 2016].itertuples()
        }
        for row in records:
            key = tuple(row[1:4])
            if row[7] == "剔除":
                assert key not in obs and row[8:10] == ["", ""]
            else:
                assert obs[key][:2] == (int(row[8]), int(row[9]))
                if row[7] == "修正":
                    assert "历史销量复核" in obs[key][2]


def test_high_does_not_modify_unrelated_values():
    from backend.high_sales import release, rerank
    from audit_groups import original
    from backend.history_clean import baseline

    months = original()
    final = baseline()
    for m, patch in release()["months"].items():
        rows = months[m]
        out = rerank(rows, patch)
        assert [tuple(x) for x in out] == [x for x in final if x[0] == m]
        old = {(r[2], r[4], str(r[6])): r for r in rows}
        changed = {tuple(e["key"]): e["new"] for e in patch["edits"]}
        for r in out:
            k = (r[2], r[4], str(r[6]))
            before = old.pop(k)
            assert r[3] == changed.get(k, before[3])
            assert r[5:] == before[5:]
        assert set(old) == {k for k, v in changed.items() if v is None}


def test_high_rejects_modified_source():
    from backend.high_sales import release, rerank
    from audit_groups import original

    month = "2015-01"
    original_rows = original()[month]
    patch = release()["months"][month]
    broken = [r[:] for r in original_rows]
    broken[0][3] += 1
    with pytest.raises(ValueError, match="内容已变化"):
        rerank(broken, patch)
    with pytest.raises(ValueError, match="无效的销量变更"):
        rerank(original_rows, {**patch, "edits": patch["edits"] * 2})
