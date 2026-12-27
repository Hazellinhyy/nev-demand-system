"""已保存的预测只和随后配对的销量比较。复核时不训练、不写回快照。"""

from math import sqrt

import pandas as pd
import pytest

from backend.core.database import db_conn
from backend.domain import forecasting
from backend.services import experiment_service, forecast_outcomes

RUNS = "/api/forecast-runs"


def archived(client, headers):
    history = client.get(
        "/api/forecast/history", params={"vehicle": "Model Y"}, headers=headers
    ).json()
    assert history["last_observation"] == "2026-05"
    r = client.post(
        "/api/forecast/reports",
        json={
            "vehicle": "Model Y",
            "algorithm": "移动平均",
            "energy_type": "新能源汽车",
            "horizon": 6,
            "expected_digest": history["version_digest"],
        },
        headers=headers,
    )
    r.raise_for_status()
    return f"{RUNS}/{r.json()['id']}"


def test_saved_values_reconcile_after_update_without_refitting(client, register_login, monkeypatch):
    _, admin = register_login(admin=True)
    path = archived(client, admin)
    original = client.get(path, headers=admin).json()
    single = original["result"]["single"]
    url = path + "/outcomes"

    def forbidden(*args):
        pytest.fail("事后核对应读取原报告，不能重新拟合")

    monkeypatch.setattr(forecasting, "_predict_named", forbidden)
    before = client.get(url, headers=admin).json()
    assert before["paired"] == 0 and before["metrics"] is None
    assert all(p["actual"] is None and p["error"] is None for p in before["points"])
    current = {**admin, "X-NEV-Version": "extended"}
    after = client.get(url, headers=current).json()
    assert after["paired"] == 5 and after["cutoff"] == "2026-10"
    assert after["forecast_digest"] == single["version_digest"] != after["version_digest"]
    assert [p["actual"] for p in after["points"]] == [38654, 25158, 29260, 50359, 7807, None]
    assert [p["predicted"] for p in after["points"]] == single["forecast_values"]
    errors = [p["predicted"] - p["actual"] for p in after["points"][:5]]
    assert [p["error"] for p in after["points"]] == [*errors, None]
    assert after["metrics"]["mae"] == round(sum(map(abs, errors)) / 5, 3)
    assert after["metrics"]["rmse"] == round(sqrt(sum(e * e for e in errors) / 5), 3)
    assert client.get(path, headers=current).json() == original
    assert client.get(url, headers=admin).json() == before


def test_outcomes_recheck_access_and_integrity(client, register_login):
    _, admin = register_login(admin=True)
    viewer, headers = register_login()
    path = archived(client, admin)
    url = path + "/outcomes"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=headers).status_code == 403
    assert (
        client.patch(
            f"/api/admin/users/{viewer['id']}", headers=admin, json={"role": "analyst"}
        ).status_code
        == 200
    )
    login = client.post(
        "/api/auth/login", json={"username": viewer["username"], "password": "TestPass123"}
    ).json()
    analyst = {"Authorization": "Bearer " + login["token"]}
    assert client.get(url, headers=analyst).status_code == 404
    assert client.get(archived(client, analyst) + "/outcomes", headers=analyst).status_code == 200
    with db_conn() as c:
        c.execute(
            "UPDATE forecast_runs SET result_json=json_set(result_json,'$.single.forecast_values[0]',-1) WHERE id=?",
            (int(path.split("/")[-1]),),
        )
    assert client.get(url, headers=admin).status_code == 409


def test_no_matching_by_name_only_or_assuming_zero(client, register_login, monkeypatch):
    _, admin = register_login(admin=True)
    url = archived(client, admin) + "/outcomes"
    current = {**admin, "X-NEV-Version": "extended"}
    original = forecast_outcomes.filtered_sales

    def modified(scope, snap):
        assert scope == "新能源汽车"
        d = original(scope, snap)
        d = d.loc[d.vehicle.eq("Model Y")].copy()
        d.loc[d.month.eq("2026-06-01"), "maker"] = "不同厂商"
        d.loc[d.month.eq("2026-07-01"), "sales"] = 0
        if duplicate:
            d = pd.concat([d, d.loc[d.month.eq("2026-08-01")]])
        return d

    monkeypatch.setattr(forecast_outcomes, "filtered_sales", modified)
    duplicate = False
    pending = client.get(url, headers=current).json()
    assert pending["paired"] == 4
    assert pending["points"][0]["actual"] is None
    assert pending["points"][1]["actual"] == 0
    assert pending["points"][1]["error"] == pending["points"][1]["predicted"]
    duplicate = True
    ambiguous = client.get(url, headers=current).json()
    assert ambiguous["paired"] == 0 and ambiguous["metrics"] is None
    assert "不唯一" in ambiguous["points"][2]["status"]


def test_historical_alias_is_frozen_before_new_names_appear(client, register_login):
    user, admin = register_login(admin=True)
    vehicle = "魏牌 高山"
    history = client.get("/api/forecast/history", params={"vehicle": vehicle}, headers=admin).json()
    body = {
        "vehicle": vehicle,
        "horizon": 6,
        "algorithm": "移动平均",
        "expected_digest": history["version_digest"],
    }
    rid = client.post("/api/forecast/reports", headers=admin, json=body).json()["id"]
    record = client.get(f"{RUNS}/{rid}", headers=admin).json()
    assert record["vehicle"] == history["vehicle"] == "魏牌 高山新能源"
    assert record["energy_type"] == "全部能源类型"
    current = {**admin, "X-NEV-Version": "extended"}
    after = client.get(f"{RUNS}/{rid}/outcomes", headers=current).json()
    assert [point["actual"] for point in after["points"]] == [4920, 5505, 4652, 3740, 6103, None]
    # 早期单车归档记录查询名，复核沿用原基准版解析规则，不改写旧名称。
    legacy = experiment_service._store_single(
        user, {**record["result"]["single"], "vehicle": vehicle}
    )
    original = f"{RUNS}/{legacy['id']}"
    assert client.get(original + "/outcomes", headers=current).json()["points"] == after["points"]
    assert client.get(original, headers=current).json()["vehicle"] == vehicle
    # 延伸版中原名和修订名同时存在。只查询原名时不可自动拼入修订名的销量。
    other = client.get("/api/forecast/history", params={"vehicle": vehicle}, headers=current).json()
    assert other["vehicle"] == vehicle and other["history_values"][-1] == 364
