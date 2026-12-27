"""实验报告。只在 pytest 的临时 SQLite 中保存实验。"""

import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import BytesIO

import numpy as np
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.core.database import db_conn
from backend.domain import forecasting
from backend.main import app
from backend.services import auth_service
from backend.services import experiment_service as experiments

client = TestClient(app)
runs = "/api/forecast-runs"


@pytest.fixture()
def accounts(isolated_local_db, monkeypatch):
    monkeypatch.setattr(
        forecasting, "_predict_named", lambda values, steps, name, issues: np.full(steps, 2.75)
    )
    result = {}
    for role in ("admin", "analyst", "viewer", "other"):
        payload = {"username": f"report_{role}", "password": "TestPass123"}
        if role == "admin":
            auth_service.initialize_admin(**payload)
        else:
            created = client.post("/api/auth/register", json=payload)
            assert created.status_code == 200
            if role in {"analyst", "other"}:
                changed = client.patch(
                    f"/api/admin/users/{created.json()['user_id']}",
                    headers=result["admin"],
                    json={"role": "analyst"},
                )
                assert changed.status_code == 200
        auth = client.post("/api/auth/login", json=payload).json()
        result[role] = {"Authorization": "Bearer " + auth["token"]}
    return result


def compare(headers):
    response = client.get(
        "/api/compare",
        headers=headers,
        params={"vehicle": "Model Y", "energy_type": "新能源汽车", "horizon": 3},
    )
    assert response.status_code == 200
    return response.json()


def save(headers, comparison):
    result = client.post(
        runs,
        headers=headers,
        json={
            "comparison": comparison,
            "metrics": {"mae": -1},
            "algorithm": "客户端未核实的算法",
        },
    )
    assert result.status_code == 200, result.text
    return result.json()["id"]


def test_snapshot_is_bound_to_execution_and_replay_ignores_current_version(accounts, monkeypatch):
    h = accounts["analyst"]
    comp = compare(h)
    assert comp["extrapolation_enabled"] is True
    assert comp["train_months"] + comp["test_months"] == comp["history_months"]
    assert comp["results"][0]["validation_forecast_raw"][0] == 2.75
    assert comp["results"][0]["validation_forecast"][0] == 3
    bad = deepcopy(comp)
    bad["results"][0]["rmse"] = -999
    for headers, item in [
        (h, bad),
        (accounts["other"], comp),
        ({**h, "X-NEV-Version": "extended"}, comp),
    ]:
        assert client.post(runs, headers=headers, json={"comparison": item}).status_code == 409
    rid = save(h, comp)
    url = f"{runs}/{rid}"
    record = client.get(url, headers=h).json()
    assert record["metrics"]["mae"] == comp["results"][0]["mae"]
    assert record["algorithm"] == comp["best_by_rmse"]
    assert not record["summary_only"] and record["can_rerun"]
    config = record["config"]
    assert config["train_start"] == comp["history_labels"][0]
    assert config["test_start"] == comp["history_labels"][-comp["test_months"]]
    assert config["source_digest"] == comp["source_digest"]
    assert config["input_digest"] == comp["input_digest"]
    assert config["source_digest"] != config["input_digest"]
    assert len(config["input_digest"]) == len(config["version_digest"]) == 64
    assert config["version_digest"] == comp["version_digest"]
    assert config["source_digest"] == comp["base_file_digest"][:12]
    assert config["parameters"]["随机森林"]["random_state"] == 42
    assert config["libraries"]["numpy"] == np.__version__
    assert "snapshot_token" not in record["result"]["comparison"]
    report = client.get(url + "/report.md", headers=h).content
    monkeypatch.setattr(
        experiments, "_capture_inputs", lambda *args: pytest.fail("历史记录读了当前数据")
    )
    monkeypatch.setattr(
        forecasting, "_predict_named", lambda values, steps, name, issues: np.full(steps, 5.25)
    )
    shifted = {**h, "X-NEV-Version": "extended"}
    assert client.get(url + "/report.md", headers=shifted).content == report
    book = load_workbook(BytesIO(client.get(url + "/export.xlsx", headers=shifted).content))
    assert book["回测明细"]["E2"].value == 2.75
    assert book["样本外推"]["D2"].value == 2.75
    raw = "".join(str(r[1]) for r in list(book["完整快照"].values)[1:])
    assert json.loads(raw) == record["result"]
    second = client.post(url + "/rerun", headers=shifted).json()["id"]
    child = client.get(f"{runs}/{second}", headers=shifted).json()
    assert child["parent_id"] == rid and second != rid
    assert child["config"]["source_digest"] == config["source_digest"]
    assert child["config"]["input_digest"] == config["input_digest"]
    assert child["config"]["version_key"] == "baseline"
    assert child["metrics"]["forecast_raw"] == [5.25] * 3
    assert client.get(url, headers=h).json() == record
    publish = f"/api/admin/forecast-runs/{rid}/publish"
    admin = accounts["admin"]
    assert client.patch(publish, json={"published": True}, headers=admin).status_code == 200
    with db_conn() as conn:
        conn.execute(
            "UPDATE forecast_runs SET result_json=json_set(result_json, "
            "'$.comparison.history_values[0]', -10) WHERE id=?",
            (rid,),
        )
    assert client.post(url + "/rerun", headers=h).status_code == 409
    for path in (url, url + "/report.md", url + "/export.xlsx"):
        assert client.get(path, headers=accounts["viewer"]).status_code == 409
    broken = client.get(runs, headers=accounts["viewer"]).json()["items"][0]
    assert broken["integrity_error"] and not broken["can_rerun"]
    assert "result_json" not in broken and "result" not in broken
    assert client.patch(publish, json={"published": True}, headers=admin).status_code == 409
    assert client.patch(publish, json={"published": False}, headers=admin).status_code == 200


def test_permissions_and_filters_apply_before_pagination_and_download(accounts):
    user, admin, viewer, other = [accounts[k] for k in ("analyst", "admin", "viewer", "other")]
    comp = compare(user)
    rid = save(user, comp)
    url = f"{runs}/{rid}"
    save(other, compare(other))
    day = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    filters = dict(
        vehicle="Model",
        energy_type="新能源汽车",
        algorithm=comp["best_by_rmse"],
        username="report_analyst",
        date_from=day,
        date_to=day,
        version="baseline",
        kind="compare",
        page_size=1,
    )
    result = client.get(runs, params=filters, headers=admin).json()
    assert result["total"] == 1 and result["items"][0]["id"] == rid
    compact = client.get(runs, params={"compact": True}, headers=user).json()["items"][0]
    assert compact["id"] == rid and "result" not in compact and "result_json" not in compact
    assert client.get(runs, params={"page_size": 1}, headers=admin).json()["total"] == 2
    for field, value in dict(
        vehicle="不存在",
        energy_type="插电式混合动力",
        algorithm="ARIMA",
        username="nobody",
        version="extended",
        kind="battery",
        date_to="2000-01-01",
    ).items():
        assert client.get(runs, params={field: value}, headers=admin).json()["total"] == 0
    assert (
        client.get(
            runs, params={"date_from": "2026-02-01", "date_to": "2026-01-01"}, headers=admin
        ).status_code
        == 400
    )
    assert client.get(runs, headers=user).json()["total"] == 1
    assert client.get(runs, headers=viewer).json()["total"] == 0
    paths = [url, url + "/report.md", url + "/export.xlsx"]
    for path in paths:
        assert client.get(path).status_code == 401
        assert client.get(path, headers=viewer).status_code == 404
        assert client.get(path, headers=other).status_code == 404
    assert client.post(url + "/rerun", headers=other).status_code == 404
    publish = f"/api/admin/forecast-runs/{rid}/publish"
    assert client.patch(publish, json={"published": True}, headers=user).status_code == 403
    assert client.patch(publish, json={"published": True}, headers=admin).status_code == 200
    assert client.post(url + "/rerun", headers=viewer).status_code == 403
    public = client.get(url, headers=viewer).json()
    assert public["result"]["comparison"]["results"] == comp["results"]
    assert public["config"]["train_start"] and not public["can_rerun"]
    for output in (public, client.get(runs, params={"compact": True}, headers=viewer).json()):
        assert comp["input_digest"] not in json.dumps(output)
        assert comp["version_digest"] not in json.dumps(output)
        assert "parameters" not in json.dumps(output)
    viewer_md, analyst_md = [
        client.get(url + "/report.md", headers=h).content.decode("utf-8-sig")
        for h in (viewer, user)
    ]
    assert viewer_md.endswith("\n")
    assert viewer_md == analyst_md.split("\n<details>\n<summary>实验复现信息</summary>")[0]
    assert comp["input_digest"] in analyst_md
    assert comp["input_digest"] not in viewer_md and comp["version_digest"] not in viewer_md
    assert "基准数据集" in viewer_md and "forecast_raw" not in viewer_md
    assert "## 回测明细" in viewer_md and "## 销量与能源依据" in viewer_md
    for model in comp["results"]:
        assert f"| {comp['forecast_labels'][0]} | {model['algorithm']} | 3 | 2.75 |" in viewer_md
        assert (
            f"| {comp['history_labels'][-1]} | {comp['history_values'][-1]} | {model['algorithm']} | 3 | 2.75 |"
            in viewer_md
        )
    viewer_book, analyst_book = [
        load_workbook(BytesIO(client.get(url + "/export.xlsx", headers=h).content))
        for h in (viewer, user)
    ]
    for sheet in ("完整快照", "实验复现信息"):
        assert sheet not in viewer_book and analyst_book[sheet].sheet_state == "hidden"
    for sheet in viewer_book:
        assert comp["input_digest"] not in str(list(sheet.values))
        assert comp["version_digest"] not in str(list(sheet.values))
        other_sheet = analyst_book[sheet.title]
        assert list(sheet.values) == [row[: sheet.max_column] for row in other_sheet.values]
    assert viewer_book["回测明细"]["E2"].value == 2.75
    for path in paths:
        assert client.get(path, headers=viewer).status_code == 200
    assert client.patch(publish, json={"published": False}, headers=admin).status_code == 200
    for path in paths:
        assert client.get(path, headers=viewer).status_code == 404


def test_legacy_summary_is_never_reconstructed(accounts, monkeypatch):
    h = accounts["admin"]
    rid = client.post(
        runs, headers=h, json={"vehicle": "Model Y", "algorithm": "=1+1", "metrics": {"rmse": 1.23}}
    ).json()["id"]
    url = f"{runs}/{rid}"
    monkeypatch.setattr(experiments, "_evaluate", lambda *args: pytest.fail("旧摘要不允许重算"))
    assert client.get(url, headers=h).json()["summary_only"]
    assert client.post(url + "/rerun", headers=h).status_code == 409
    assert "仅摘要" in client.get(url + "/report.md", headers=h).content.decode("utf-8-sig")
    book = load_workbook(BytesIO(client.get(url + "/export.xlsx", headers=h).content))
    assert "回测明细" not in book.sheetnames
    assert all(c.data_type != "f" for sheet in book for row in sheet for c in row)


def test_catalog_matches_live_presets_and_optional_dependency(accounts, monkeypatch):
    from backend.services import algorithm_catalog as catalog

    original = catalog.import_module

    def without_xgb(name):
        if name == "xgboost":
            raise OSError("openmp")
        return original(name)

    monkeypatch.setattr(catalog, "import_module", without_xgb)
    assert client.get("/api/algorithms").status_code == 401
    rows = client.get("/api/algorithms", headers=accounts["viewer"]).json()["items"]
    assert [r["name"] for r in rows if r["kind"] == "compare"] == forecasting.ALGORITHM_NAMES
    by_name = {r["name"]: r for r in rows}
    assert by_name["SARIMA"]["parameters"]["seasonal_order"] == [1, 1, 1, 12]
    assert not by_name["XGBoost"]["available"] and "xgboost" in by_name["XGBoost"]["reason"]
    assert by_name["随机森林"]["available"]
    assert {r["kind"] for r in rows} == {"compare", "rolling", "battery", "single"}
    assert by_name["车群季节修正"]["parameters"]["horizon"] == 3


@pytest.mark.parametrize("kind", ["rolling", "battery"])
def test_research_snapshot_keeps_nested_inputs_and_separate_tables(accounts, kind):
    h = accounts["admin"]
    user = client.get("/api/auth/me", headers=h).json()
    user = user.get("user", user)
    result = {
        "vehicle": "研究样本",
        "version": "reference-1",
        "horizon": 6,
        "algorithm": kind,
        "inputs": {"evidence": ["来源" * 20000]},
        "vehicles": [{"vehicle": "研究样本", "digest": "a" * 64, "low": 1.1, "high": 2.0}],
        "metrics": {"mae": 1.3},
        "series": [{"month": "2026-10", "future": True, "actual": None}],
        "scores": [{"name": "算法", "mae": 1.3}],
        "details": [{"step": 1, "value": 1.2}],
    }
    rid = experiments.save_research_snapshot(user, kind, "测试研究", result)
    url = f"{runs}/{rid}"
    saved = client.get(url, headers=h).json()
    assert saved["kind"] == kind and saved["result"]["research"] == result
    assert not saved["summary_only"] and len(saved["config"]["input_digest"]) == 64
    book = load_workbook(BytesIO(client.get(url + "/export.xlsx", headers=h).content))
    assert {"月度序列", "模型评分", "逐项明细"} <= set(book.sheetnames)
    raw = "".join(str(r[1]) for r in list(book["完整快照"].values)[1:])
    assert json.loads(raw)["research"] == result
    assert "2026-10" in client.get(url + "/report.md", headers=h).content.decode("utf-8-sig")
    client.patch(
        f"/api/admin/forecast-runs/{rid}/publish", json={"published": True}, headers=h
    ).raise_for_status()
    viewer = accounts["viewer"]
    public = client.get(url, headers=viewer).json()
    assert public == client.get(runs, headers=viewer).json()["items"][0]
    assert "inputs" not in public["result"]["research"]
    assert "a" * 64 not in json.dumps(public)
    assert public["result"]["research"]["vehicles"][0]["high"] == 2.0
    assert saved["config"]["input_digest"] not in json.dumps(public)
    for section in ("series", "scores", "details", "metrics"):
        assert public["result"]["research"][section] == result[section]
    for key in ("result", "config", "metrics"):
        assert json.loads(public[key + "_json"]) == public[key]
    assert client.get(url, headers=h).json()["result"] == saved["result"]


def test_unavailable_model_does_not_publish_runtime_errors(accounts, monkeypatch):
    def unavailable(*args):
        raise RuntimeError("/private/tmp/upstream.xlsx")

    monkeypatch.setattr(forecasting, "_predict_named", unavailable)
    comp = compare(accounts["analyst"])
    assert not comp["best_by_rmse"]
    assert all(r["status"] == "计算失败，未参与评选" and r["rmse"] is None for r in comp["results"])
    assert "/private/tmp" not in json.dumps(comp)


def test_replay_comparison_preserves_original_candidates(accounts, monkeypatch):
    from backend.domain.forecasting.registry import LEGACY_NAMES, WEIGHTED

    h = accounts["analyst"]
    with monkeypatch.context() as previous:
        previous.setattr(experiments, "ALGORITHM_NAMES", LEGACY_NAMES)
        parent = save(h, compare(h))
    assert WEIGHTED in {r["algorithm"] for r in compare(h)["results"]}
    child = client.post(f"{runs}/{parent}/rerun", headers=h).json()["id"]
    detail = client.get(f"{runs}/{child}", headers=h).json()
    assert detail["parent_id"] == parent
    assert tuple(r["algorithm"] for r in detail["result"]["comparison"]["results"]) == LEGACY_NAMES
    assert set(detail["config"]["parameters"]) == set(LEGACY_NAMES)


@pytest.mark.parametrize("ext", ["export.xlsx", "report.md"])
def test_immediate_export_is_bound_to_displayed_version(accounts, ext, monkeypatch):
    h = accounts["analyst"]
    comp = compare(h)
    params = {
        "vehicle": "Model Y",
        "horizon": 3,
        "energy_type": "新能源汽车",
        "version_digest": comp["version_digest"],
    }
    path = "/api/experiment/" + ext
    assert client.get(path, params=params, headers=h).status_code == 200
    monkeypatch.setattr(experiments, "_evaluate", lambda *a: pytest.fail("版本不符时不可继续拟合"))
    changed = {**h, "X-NEV-Version": "extended"}
    assert client.get(path, params=params, headers=changed).status_code == 409
