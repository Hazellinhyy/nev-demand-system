from backend.services import update_worker as update_center
from backend.core.database import db_conn
from backend.core.version_context import ACTIVE
from backend.services import forecast_service, scheduler_service
from backend.services import market_service as market


def test_gate_and_role_boundaries(client, register_login):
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


def test_automatic_sales_chain_and_restart(client, register_login):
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
    from backend.verification.audit import BUNDLE, load_json

    with db_conn() as c:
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
    with db_conn() as c:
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
    assert len(market.get_extended_sales()) == 71717


def test_corrupt_month_is_not_applied(monkeypatch):
    from backend.verification.audit import BUNDLE, load_json

    def bad(month, cb):
        data = load_json(BUNDLE / "2026-10.json")
        data["month"] = month
        return data

    monkeypatch.setattr(update_center, "collect", bad)
    with db_conn() as c:
        idx = c.execute("INSERT INTO ev_runs(state) VALUES('运行中')").lastrowid
    assert update_center.sales_job(idx, "next", "测试")[0] == "失败"
    assert len(market.get_extended_sales()) == 71717
    with db_conn() as c:
        assert update_center.next_month(c) == "2026-11"


def test_scheduler_and_failure(monkeypatch, client, register_login):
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
    start = update_center.start

    def tracked_start(*args, **kwargs):
        actions.append(args)
        return start(*args, **kwargs)

    monkeypatch.setattr(update_center, "start", tracked_start)
    monkeypatch.setattr(update_center, "next_month", lambda *a: "2026-06")
    with db_conn() as c:
        c.execute("UPDATE ev_config SET next_run=0")
    with monkeypatch.context() as patch:
        patch.setattr(update_center, "sales_job", lambda *a: ("无变化", "已检查"))
        patch.setattr(update_center.sc, "run", lambda *a, **kw: ("无变化", "已检查"))
        patch.setattr(update_center, "reload_view", lambda: None)
        scheduler_service.run_scheduler_tick()
        assert update_center.LOCK.acquire(timeout=5)
        update_center.LOCK.release()
        scheduler_service.run_scheduler_tick()
    assert actions == [("both", "定时任务")]

    def fail(month, report):
        raise RuntimeError("test failure")

    monkeypatch.setattr(update_center, "collect", fail)
    with db_conn() as c:
        idx = c.execute("INSERT INTO ev_runs(state) VALUES('运行中')").lastrowid
    assert update_center.LOCK.acquire(False)
    update_center.execute(idx, "verify", "检查")
    d = client.get("/api/update-center/summary", headers=admin).json()
    assert d["jobs"][0]["state"] == "失败" and d["gate"]["sales_pass"]
    assert len(market.get_extended_sales()) == 71717 and len(market.RAW_SALES) == 68641


def test_all_five_auto_months_preserve_timeline():
    token = ACTIVE.set("extended")
    try:
        for n, count in [("星愿", 26), ("小米SU7", 31), ("Model Y", 69)]:
            s = forecast_service._series_for_vehicle(n, "新能源汽车")
            assert len(s) == count and forecast_service.time_scope(s)["as_of"] == "2026-10"
    finally:
        ACTIVE.reset(token)
    assert market.get_versions()["baseline"] == "2026-05"
