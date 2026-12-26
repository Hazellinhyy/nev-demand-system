"""复算同一批车系的预测、误差和电量，确认补证与配置没有泄漏未来信息。"""

from statistics import median

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.routers.auth import router as auth_router
from backend.api.routers.research import router as research_router
from backend.api.routers.research_comparison import router
from backend.core.version_context import version_scope_middleware
from backend.services import auth_service
from backend.services import research_comparison as comparison

URL = "/api/research/comparison"


@pytest.fixture
def api(isolated_local_db):
    app = FastAPI()
    app.middleware("http")(version_scope_middleware)
    for endpoint in (auth_router, research_router, router):
        app.include_router(endpoint)
    return TestClient(app, headers={"X-NEV-Version": "extended"})


def _login(client, *, admin=True):
    user = dict(username="panel_admin" if admin else "panel_viewer", password="TestPass123")
    if admin:
        auth_service.initialize_admin(**user)
    else:
        assert client.post("/api/auth/register", json=user).status_code == 200
    login = client.post("/api/auth/login", json=user)
    assert login.status_code == 200
    client.headers.update({"Authorization": "Bearer " + login.json()["token"]})


def _books(client):
    response = client.get("/api/research/overview")
    assert response.status_code == 200
    return [b["key"] for b in response.json()["books"] if b["kind"] == "rolling" and b["builtin"]]


def _run(client, params, version="extended"):
    result = client.post(URL, json=params, headers={"X-NEV-Version": version})
    assert result.status_code == 200, result.text[:300]
    return result.json()


def test_authorization_and_matching(api):
    assert api.post(URL, json={}).status_code == 401
    _login(api, admin=False)
    assert api.post(URL, json={}).status_code == 403
    _login(api)
    keys = _books(api)
    for changes in (
        {"books": keys[:1]},
        {"books": [keys[0], keys[0]]},
        {"change_pct": -1},
        {"change_pct": 101},
        {"horizon": 2},
        {"horizon": True},
        {"gate": 1.5},
        {"save": True},
    ):
        assert api.post(URL, json={"books": keys, **changes}).status_code == 422
    assert api.post(URL, json={"books": ["0" * 64, keys[0]]}).status_code == 404
    assert api.post(URL, json={"books": keys, "release_id": 999999}).status_code == 404


def test_actual_workbooks_and_scenarios(api):
    _login(api)
    keys = _books(api)
    assert len(keys) == 4
    release = api.post("/api/research/sync").json()
    params = {"books": keys, "gate": 0.4, "change_pct": 12, "release_id": release["release_id"]}
    result = _run(api, params)
    assert result["release_id"] == params["release_id"]
    assert result["version_key"] == "extended" and result["as_of"] == "2026-09"
    assert result["months"] == ["2026-10", "2026-11", "2026-12", "2027-01", "2027-02", "2027-03"]
    assert [v["book"] for v in result["vehicles"]] == keys
    cars = {v["vehicle"]: v for v in result["vehicles"]}
    for car in cars.values():
        single = api.post(
            "/api/research/rolling",
            json={"book": car["book"], "gate": 0.4, "release_id": result["release_id"]},
        ).json()
        assert car["history"] + car["forecast"] == single["series"]
        assert all(not p["future"] for p in car["history"])
        assert all(p["future"] for p in car["forecast"])
        assert sum(p["actual"] is not None for p in car["forecast"]) == 2
        assert car["scores"] == [
            s
            for s in single["scores"]
            if s["horizon"] == 6 and s["name"] in ("销量回归", "特征修正")
        ]
        basis = car["capacity"]
        assert len(basis["digest"]) == 64
        assert all(c["start"] <= basis["month"] <= result["as_of"] for c in basis["configs"])
        caps = {c["kwh"] for c in basis["configs"]}
        assert (basis["kwh_min"], basis["kwh_median"], basis["kwh_max"]) == (
            min(caps),
            median(caps),
            max(caps),
        )
    scenarios = result["scenarios"]
    assert [s["name"] for s in scenarios] == ["保守", "基准", "乐观"]
    assert scenarios[0]["gwh"] < scenarios[1]["gwh"] < scenarios[2]["gwh"]
    for scenario, change, field in zip(
        scenarios, (-12, 0, 12), ("kwh_min", "kwh_median", "kwh_max"), strict=True
    ):
        assert scenario["change_pct"] == change and len(scenario["points"]) == 24
        for point in scenario["points"]:
            car = cars[point["vehicle"]]
            step = result["months"].index(point["month"])
            forecast = car["forecast"][step]["stage_two"]
            assert point["forecast_sales"] == forecast
            assert point["sales"] == pytest.approx(forecast * (1 + change / 100))
            assert point["kwh"] == car["capacity"][field]
            assert point["gwh"] == pytest.approx(point["sales"] * point["kwh"] / 1_000_000)
        for field in ("sales", "gwh"):
            assert scenario[field] == pytest.approx(sum(row[field] for row in scenario["points"]))
            for month in scenario["monthly"]:
                rows = [p for p in scenario["points"] if p["month"] == month["month"]]
                assert len(rows) == 4 and month[field] == pytest.approx(sum(r[field] for r in rows))


def test_later_sales_and_events_do_not_train_models(api, monkeypatch):
    _login(api)
    params = {"books": _books(api)[:2], "horizon": 3}
    baseline = _run(api, params, "baseline")
    original = comparison.event_signals

    def delayed(book):
        return original(book) + [
            {"month": book["cutoff"], "available": "2026-10", "kind": "policy", "value": 999}
        ]

    monkeypatch.setattr(comparison, "event_signals", delayed)
    extended = _run(api, params)
    assert baseline["version_digest"] != extended["version_digest"]
    for a, b in zip(baseline["vehicles"], extended["vehicles"], strict=True):
        assert a["capacity"]["month"] == "2026-05" and b["capacity"]["month"] == "2026-09"
        assert a["forecast"][0]["actual"] is None and b["forecast"][0]["actual"] is not None
        assert a["scores"] == b["scores"]
        assert len(a["forecast"]) == 3
        for column in ("stage_one", "stage_two"):
            assert [p[column] for p in a["forecast"]] == [p[column] for p in b["forecast"]]


def test_capacity_gaps_and_no_correction(api, monkeypatch):
    _login(api)
    keys = _books(api)[:2]
    first = _run(api, {"books": keys, "horizon": 1, "gate": 0})
    ranges = comparison.vehicle_ranges

    def incomplete(cutoff, snapshot):
        first_name = first["vehicles"][0]["vehicle"]
        return [r for r in ranges(cutoff, snapshot) if r["vehicle"] == first_name]

    monkeypatch.setattr(comparison, "vehicle_ranges", incomplete)
    result = _run(api, {"books": keys, "horizon": 1, "gate": 0, "change_pct": 100})
    for vehicle in result["vehicles"]:
        (point,) = vehicle["forecast"]
        assert point["stage_one"] == point["stage_two"]
    for scenario in result["scenarios"]:
        covered, missing = scenario["points"]
        assert covered["gwh"] is not None and missing["gwh"] is None and missing["kwh"] is None
        assert scenario["gwh"] is None and scenario["monthly"][0]["gwh"] is None
    assert result["scenarios"][0]["sales"] == 0


@pytest.mark.parametrize("horizon", [1, 3, 6])
def test_paired_ablation_uses_the_same_origins_for_every_method(api, horizon):
    from statistics import mean

    _login(api)
    keys = _books(api)
    result = _run(api, {"books": keys, "horizon": horizon})
    for car in result["vehicles"]:
        source = api.post("/api/research/rolling", json={"book": car["book"]}).json()
        rows = [r for r in source["details"] if r["horizon"] == horizon]
        stat = car["ablation"]
        assert stat["origins"] == 16 - horizon
        assert stat["months"] == 15
        assert stat["count"] == len(rows) == horizon * (16 - horizon)
        assert stat["changed"] == sum(abs(r["销量回归"] - r["特征修正"]) > 1e-6 for r in rows)
        diffs = [abs(r["销量回归"] - r["actual"]) - abs(r["特征修正"] - r["actual"]) for r in rows]
        assert stat["improved"] == sum(d > 1e-6 for d in diffs)
        assert stat["worsened"] == sum(d < -1e-6 for d in diffs)
        for model, field in (
            ("上月值", "naive_mae"),
            ("销量回归", "regression_mae"),
            ("特征修正", "adjusted_mae"),
        ):
            assert stat[field] == pytest.approx(mean(abs(r[model] - r["actual"]) for r in rows))
        if car["vehicle"] == "宏光MINIEV":
            assert stat["changed"] == 0
