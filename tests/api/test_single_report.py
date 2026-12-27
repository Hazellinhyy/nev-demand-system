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


def test_report_pages_follow_publication_and_filtered_visibility(client, register_login):
    _, admin = register_login(admin=True)
    _, viewer = register_login()
    body, _ = setup_report(client, admin)
    ids = [client.post(CREATE, json=body, headers=admin).json()["id"] for _ in range(3)]

    def publish(rid, visible):
        client.patch(
            f"/api/admin/forecast-runs/{rid}/publish", json={"published": visible}, headers=admin
        ).raise_for_status()

    def page(headers, **filters):
        return client.get(
            RUNS,
            params={"page": 2, "page_size": 1, "compact": True, **filters},
            headers=headers,
        ).json()

    # 最新一条始终私有，普通用户只能在其余可见记录中翻页。
    publish(ids[0], True)
    publish(ids[1], True)
    second = page(viewer)
    assert second["page"] == 2 and second["total"] == 2
    assert [item["id"] for item in second["items"]] == [ids[0]]
    publish(ids[0], False)
    reduced = page(viewer)
    assert reduced["page"] == 1 and reduced["total"] == 1
    assert [item["id"] for item in reduced["items"]] == [ids[1]]
    assert "result" not in reduced["items"][0]
    assert page(admin)["total"] == 3
    assert page(admin, page=99)["page"] == 3
    assert page(viewer, kind="battery") == {"page": 1, "page_size": 1, "total": 0, "items": []}
    publish(ids[1], False)
    assert page(viewer) == {"page": 1, "page_size": 1, "total": 0, "items": []}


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
    detail = client.get(path, headers=viewer)
    assert run["config"]["input_digest"] not in detail.text
    assert pred["version_digest"] not in detail.text
    assert detail.json()["result"]["single"]["forecast_values"] == pred["forecast_values"]
    pdf = client.get(path + "/report.pdf", headers=viewer)
    assert pdf.headers["content-type"] == "application/pdf"
    pages = PdfReader(BytesIO(pdf.content)).pages
    content = "".join(page.extract_text() for page in pages)
    assert (
        "Model Y" in content and pred["version_digest"][:12] in content and "数据截止后" in content
    )
    excel = client.get(path + "/export.xlsx", headers=viewer)
    book = openpyxl.load_workbook(BytesIO(excel.content))
    assert len(getattr(book["预测报告"], "_charts", ())) == 1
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


def test_backup_with_single_report_and_metadata_corruption(
    client, register_login, tmp_path, monkeypatch
):
    from backend.core import config
    from backend.db import migrator

    _, admin = register_login(admin=True)
    body, _ = setup_report(client, admin)
    rid = client.post(CREATE, json=body, headers=admin).json()["id"]
    path = f"{RUNS}/{rid}"
    archived = client.get(path, headers=admin).json()

    def backup_reports():
        return migrator.create_backup_bundle(
            backup_root=tmp_path / "backups",
            updates_dir=config.UPDATES_DIR,
            upload_dir=config.UPLOAD_DIR,
        )

    backup = backup_reports()
    restored = tmp_path / "restore" / "system.db"
    migrator.restore_backup_bundle(backup["bundle_dir"], restored)
    monkeypatch.setattr(config, "DB_FILE", restored)
    assert client.get(path, headers=admin).json() == archived
    assert client.get(f"{path}/report.pdf", headers=admin).status_code == 200
    assert client.post(f"{path}/rerun", headers=admin).status_code == 200

    with db_conn() as c:
        c.execute("UPDATE forecast_runs SET algorithm='错误模型' WHERE id=?", (rid,))
    assert client.get(path, headers=admin).status_code == 409
    assert client.get(f"{path}/report.pdf", headers=admin).status_code == 409
    with pytest.raises(ValueError, match="摘要不匹配"):
        backup_reports()


def test_damaged_record_does_not_break_filtered_list(client, register_login):
    _, admin = register_login(admin=True)
    body, _ = setup_report(client, admin)
    intact, damaged = [client.post(CREATE, json=body, headers=admin).json()["id"] for _ in range(2)]
    with db_conn() as c:
        c.execute("UPDATE forecast_runs SET config_json='{',result_json='{' WHERE id=?", (damaged,))
    items = client.get(RUNS, headers=admin, params={"compact": True}).json()["items"]
    assert items[0]["id"] == damaged and items[0]["integrity_error"]
    assert client.get(f"{RUNS}/{damaged}", headers=admin).status_code == 409
    filtered = client.get(
        RUNS, headers=admin, params={"version": "baseline", "kind": "single"}
    ).json()
    assert [item["id"] for item in filtered["items"]] == [intact]


@pytest.mark.parametrize(
    ("result", "metrics"),
    [
        ('{"single":[1]}', "{}"),
        ('{"single":{"history_labels":1}}', "{}"),
        ("{}", '{"rmse":NaN}'),
        ("{}", '{"rmse":Infinity}'),
        ('{"single":{"history_values":[1e999]}}', "{}"),
    ],
)
def test_invalid_legacy_content_is_isolated(client, register_login, result, metrics):
    _, admin = register_login(admin=True)
    body, _ = setup_report(client, admin)
    intact, damaged = [client.post(CREATE, json=body, headers=admin).json()["id"] for _ in range(2)]
    with db_conn() as c:
        c.execute(
            "UPDATE forecast_runs SET config_json=?,result_json=?,metrics_json=? WHERE id=?",
            ('{"kind":"single"}', result, metrics, damaged),
        )
    items = client.get(RUNS, headers=admin, params={"kind": "single"}).json()["items"]
    assert items[0]["id"] == damaged and items[0]["integrity_error"]
    assert "result" not in items[0] and not items[0]["metrics"]
    assert items[1]["id"] == intact and items[1]["can_rerun"]
    assert client.get(f"{RUNS}/{damaged}", headers=admin).status_code == 409
