"""以隔离数据库的真实单车档案核对门店假设、权限、版本和工作簿。"""

from io import BytesIO

import pytest
from openpyxl import load_workbook

from backend.core.database import db_conn


@pytest.fixture
def scenario(client, register_login):
    _, admin = register_login(admin=True)
    version = client.get("/api/versions").json()["baseline_digest"]
    report = client.post(
        "/api/forecast/reports",
        json={
            "vehicle": "Model Y",
            "algorithm": "移动平均",
            "energy_type": "新能源汽车",
            "horizon": 3,
            "expected_digest": version,
        },
        headers=admin,
    )
    report.raise_for_status()
    path = f"/api/forecast-runs/{report.json()['id']}"
    archive = client.get(path, headers=admin).json()["result"]["single"]
    months = archive["forecast_labels"]
    # 经营输入只用于测试复算，市场预测数据始终来自同一份真实归档。
    payload = {
        "expected_digest": version,
        "opening_month": months[0],
        "opening_stock": 4,
        "target_stock": 3,
        "lead_months": 1,
        "months": [
            {"month": month, "incoming": incoming, "demand": demand}
            for month, incoming, demand in zip(months, [1, 2, 0], [8, 6, 2], strict=True)
        ],
    }
    return path, admin, payload, archive


def test_plan_and_workbook_are_bound_to_inputs_and_original_forecast(client, scenario):
    path, admin, payload, archive = scenario
    url = path + "/inventory-plan"
    current = {**admin, "X-NEV-Version": "extended"}
    response = client.post(url, json=payload, headers=current)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    result = response.json()
    assert result["version_changed"]
    assert result["market_cutoff"] == "2026-10"
    assert [row["market_sales"] for row in result["rows"]] == archive["forecast_values"]
    assert [row["order_month"] for row in result["rows"]] == [None, *archive["forecast_labels"][:2]]
    assert [row["shortage"] for row in result["rows"]] == [3, 4, 2]
    assert [row["additional"] for row in result["rows"]] == [0, 7, 2]
    assert result["total_unmet"] == 3
    assert result["total_shortage"] == 9
    assert result["total_demand"] == 16
    assert result["total_additional"] == 9
    params = {"format": "xlsx", "plan_digest": result["plan_digest"]}
    download = client.post(url, params=params, json=payload, headers=current)
    assert download.status_code == 200
    assert download.headers["cache-control"] == "private, no-store"
    book = load_workbook(BytesIO(download.content))
    assert book.sheetnames == ["试算依据", "逐月计划"]
    info = {str(field): value for field, value in list(book.worksheets[0].values)[1:]}
    assert info["试算摘要"] == result["plan_digest"]
    assert info["归档数据摘要"] == archive["version_digest"]
    versions = client.get("/api/versions").json()
    assert info["本次市场版本摘要"] == result["market_digest"] == versions["extended_digest"]
    assert info["本次所选市场版本"] == result["market_version"] == "最新发布版本"
    assert info["本次市场版本摘要"] != info["归档数据摘要"]
    for excel, row in zip(list(book.worksheets[1].values)[1:], result["rows"], strict=True):
        assert excel == (
            row["month"],
            row["market_sales"],
            row["demand"],
            "手填",
            row["incoming"],
            row["shortage"],
            row["opening"],
            row["additional"],
            row["order_month"],
            row["unmet"],
            row["closing"],
        )
    assert not any(c.data_type == "f" for sheet in book for line in sheet for c in line)
    book.close()
    for headers, body, query in (
        (admin, payload, params),
        (current, dict(payload, opening_stock=2), params),
        (current, payload, {"format": "xlsx"}),
    ):
        assert client.post(url, json=body, headers=headers, params=query).status_code == 409
    assert client.get(path, headers=admin).json()["result"]["single"] == archive
    with db_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM forecast_runs").fetchone()[0] == 1


def test_plan_checks_visibility_and_cannot_override_market_values(client, register_login, scenario):
    path, admin, payload, archive = scenario
    url = path + "/inventory-plan"
    viewer, login = register_login()
    assert client.post(url, json=payload).status_code == 401
    assert client.post(url, json=payload, headers=login).status_code == 403
    client.patch(
        f"/api/admin/users/{viewer['id']}", headers=admin, json={"role": "analyst"}
    ).raise_for_status()
    token = client.post(
        "/api/auth/login", json={"username": viewer["username"], "password": "TestPass123"}
    ).json()["token"]
    assert (
        client.post(url, json=payload, headers={"Authorization": "Bearer " + token}).status_code
        == 404
    )
    assert (
        client.post(url, headers=admin, json=dict(payload, expected_digest="0" * 64)).status_code
        == 409
    )
    data = dict(
        payload,
        months=[dict(payload["months"][-1], demand=None)],
        share_percent=0.5,
        opening_month=archive["forecast_labels"][-1],
    )
    row = client.post(url, headers=admin, json=data).json()["rows"][0]
    assert not row["manual"] and row["demand"] == (archive["forecast_values"][-1] + 100) // 200
    for bad in (
        dict(data, forecast_values=[100]),
        dict(data, months=payload["months"][:2], opening_month=payload["opening_month"]),
        dict(data, share_percent=None),
    ):
        assert client.post(url, headers=admin, json=bad).status_code == 422
    with db_conn() as conn:
        conn.execute(
            "UPDATE forecast_runs SET result_json=json_set(result_json,'$.single.forecast_values[0]',0)"
        )
    assert client.post(url, headers=admin, json=payload).status_code == 409
