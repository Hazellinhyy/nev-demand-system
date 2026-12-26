"""以库内实际序列生成单车报告并隔离重跑。"""

from io import BytesIO

import openpyxl
import pytest
from pypdf import PdfReader

from backend.core.database import db_conn
from backend.services import forecast_service

CREATE = "/api/forecast/reports"
RUNS = "/api/forecast-runs"


def setup_report(client, headers, horizon=3):
    opts = {
        "vehicle": "Model Y",
        "algorithm": "季节性朴素",
        "horizon": horizon,
        "energy_type": "新能源汽车",
    }
    pred = client.get("/api/forecast", params=opts, headers=headers).json()
    return {**opts, "expected_digest": pred["version_digest"]}, pred


def test_single_report_permissions_integrity_and_replay(client, register_login, monkeypatch):
    _, admin = register_login(admin=True)
    _, viewer = register_login()
    body, pred = setup_report(client, admin)
    assert client.post(CREATE, json=body).status_code == 401
    assert client.post(CREATE, json=body, headers=viewer).status_code == 403
    assert (
        client.post(CREATE, json={**body, "forecast_values": [1]}, headers=admin).status_code == 422
    )
    assert (
        client.post(CREATE, json={**body, "expected_digest": "0" * 64}, headers=admin).status_code
        == 409
    )
    response = client.post(CREATE, json=body, headers=admin)
    assert response.status_code == 200, response.text
    rid = response.json()["id"]
    path = f"{RUNS}/{rid}"
    assert client.get(RUNS + "?kind=single&compact=true", headers=admin).json()["total"] == 1
    run = client.get(path, headers=admin).json()
    assert run["kind"] == "single" and run["can_rerun"] and not run["summary_only"]
    snapshot = run["result"]["single"]
    for key, value in pred.items():
        assert snapshot[key] == value
    assert snapshot["algorithm"] == "季节性朴素"
    for ext in ("report.pdf", "report.md", "export.xlsx"):
        assert client.get(f"{path}/{ext}", headers=viewer).status_code == 404
    assert client.post(path + "/rerun", headers=viewer).status_code == 403
    client.patch(
        f"/api/admin/forecast-runs/{rid}/publish", json={"published": True}, headers=admin
    ).raise_for_status()
    pdf = client.get(path + "/report.pdf", headers=viewer)
    assert pdf.headers["content-type"] == "application/pdf"
    pages = PdfReader(BytesIO(pdf.content)).pages
    content = "".join(page.extract_text() for page in pages)
    assert (
        "Model Y" in content and pred["version_digest"][:12] in content and "数据截止后" in content
    )
    excel = client.get(path + "/export.xlsx", headers=viewer)
    book = openpyxl.load_workbook(BytesIO(excel.content))
    assert book["预测报告"]._charts
    sheet = list(book["月度销量"].values)
    assert [r[2] for r in sheet[-3:]] == pred["forecast_values"]
    assert [r[1] for r in sheet[1:-3]] == pred["history_values"]
    assert all(r[1] is None for r in sheet[-3:])
    md = client.get(path + "/report.md", headers=viewer).text
    assert "未来预测" in md and "历史实绩" in md and "季节性朴素" in md
    assert pred["version_digest"] not in md
    monkeypatch.setattr(
        forecast_service, "current_snapshot", lambda: pytest.fail("重跑不应读取新市场")
    )
    child = client.post(path + "/rerun", headers={**admin, "X-NEV-Version": "baseline"}).json()
    replay = client.get(f"{RUNS}/{child['id']}", headers=admin).json()
    assert replay["parent_id"] == rid and replay["id"] != rid
    assert run["config"]["input_digest"] == replay["config"]["input_digest"]
    assert replay["result"]["single"]["forecast_values"] == pred["forecast_values"]
    with db_conn() as db:
        db.execute(
            "UPDATE forecast_runs SET result_json=json_set(result_json,'$.single.forecast_values[0]',-1) WHERE id=?",
            (rid,),
        )
    for suffix in ("", "/export.xlsx", "/report.md", "/report.pdf"):
        assert client.get(path + suffix, headers=admin).status_code == 409
    assert client.post(path + "/rerun", headers=admin).status_code == 409


@pytest.mark.parametrize("horizon", [1, 6, 12])
def test_report_horizon(client, register_login, horizon):
    _, admin = register_login(admin=True)
    body, pred = setup_report(client, admin, horizon)
    rid = client.post(CREATE, json=body, headers=admin).json()["id"]
    result = client.get(f"{RUNS}/{rid}", headers=admin).json()["result"]["single"]
    assert len(result["forecast_labels"]) == len(result["forecast_values"]) == horizon
    assert result["history_labels"][-1] < result["forecast_labels"][0]
    assert result["metrics"] == pred["metrics"]
