"""在临时库中用随包销量复核车群模型、同期留出检验和单车报告。"""

from io import BytesIO
from math import sqrt
from statistics import mean

import openpyxl
import pytest
from pypdf import PdfReader

from backend.core.database import db_conn
from backend.repositories.experiment_repository import snapshot_digest
from backend.services import experiment_service, forecast_service, market_service, peer_forecast

FORECAST = "/api/forecast"
CREATE = FORECAST + "/reports"
RUNS = "/api/forecast-runs"
ROLLING = FORECAST + "/recommendation"
STUDY = ROLLING + "/windows"
OPTIONS = {
    "vehicle": "Model Y",
    "energy_type": "新能源汽车",
    "algorithm": "车群季节修正",
    "horizon": 3,
}
METRICS = ("mae", "rmse", "mape", "smape")


@pytest.fixture
def admin(register_login):
    _, headers = register_login(admin=True)
    return {**headers, "X-NEV-Version": "extended"}


def get(client, path, headers, **params):
    result = client.get(path, headers=headers, params=params)
    assert result.status_code == 200, result.text
    return result.json()


def weighted(sales, fit):
    level = (sales[-3] + 2 * sales[-2] + 3 * sales[-1]) / 6
    return [level * factor for factor in fit["factors"]]


def test_peer_forecast_matches_archived_basis_and_same_origin_holdout(client, admin):
    scope = {"vehicle": "Model Y", "energy_type": "新能源汽车"}
    history = get(client, FORECAST + "/history", admin, **scope)
    pred = get(client, FORECAST, admin, **OPTIONS)
    assert pred["basis_rows"] == pred["observations"] == history["observations"]
    sales = pred["history_values"]
    labels = pred["history_labels"]
    assert [row["月份"] for row in pred["basis_rows"]] == labels
    assert [row["销量"] for row in pred["basis_rows"]] == sales
    assert pred["model"] == pred["selected_model"] == pred["algorithm"] == OPTIONS["algorithm"]
    assert pred["energy_type"] == scope["energy_type"] and pred["version_key"] == "extended"

    # 同封存的未到期记录对照，不能把未来三个月当实绩或评分样本。
    study = get(client, STUDY, admin, study="peer")
    pending = study["pending"]
    saved = next(row for row in pending["records"] if row["vehicle"] == scope["vehicle"])
    context = pred["peer_inputs"]
    assert context["parameters"] == study["parameters"]
    assert pending["version"] == history["version_digest"] == pred["version_digest"]
    assert context["fit"] == pending["calibration"]
    assert context["fit"]["origin"] == labels[-1] < pred["forecast_labels"][0]
    assert pred["forecast_labels"] == pending["months"]
    assert weighted(sales, context["fit"]) == pytest.approx(saved["peer"])
    assert pred["forecast_values"] == [round(value) for value in saved["peer"]]

    rolling = get(client, ROLLING, admin, **scope, horizon=3)
    assert rolling["version_digest"] == pred["version_digest"]
    for period in rolling["periods"]:
        if period["horizon"] != 3:
            assert "peer" not in period["holdout"]["metrics"]
    holdout = next(p["holdout"] for p in rolling["periods"] if p["horizon"] == 3)
    validation = context["validation"]
    assert validation["origin"] == labels[-4] == holdout["train_end"]
    assert validation["peers"] == holdout["peer_count"] >= 10
    assert validation["sample_digest"] != context["fit"]["sample_digest"]
    assert holdout["months"] == labels[-3:] and holdout["actual"] == sales[-3:]
    expected = weighted(sales[:-3], validation)
    assert holdout["predictions"]["peer"] == pytest.approx(expected)
    pairs = list(zip(sales[-3:], expected, strict=True))
    errors = [abs(a - b) for a, b in pairs]
    scores = {
        "mae": round(mean(errors), 3),
        "rmse": round(sqrt(mean(e**2 for e in errors)), 3),
        "mape": round(mean(100 * abs(a - b) / a for a, b in pairs if a), 3),
        "smape": round(mean(200 * abs(a - b) / (a + b + 1e-9) for a, b in pairs), 3),
    }
    assert holdout["metrics"]["peer"] == scores
    assert pred["metrics"] == {
        **scores,
        "test_months": 3,
        "train_months": len(sales) - 3,
        "validation_model": OPTIONS["algorithm"],
    }


def test_validation_reproducible_before_the_holdout_and_requires_a_cohort(client, admin):
    complete = get(client, FORECAST, admin, **OPTIONS)
    # 在隔离版本中物理截去所有车型的最后三个月，复算当时实际可见的车群和待预测月份。
    rows = market_service.get_extended_sales()
    before = rows.loc[rows.month <= complete["history_labels"][-4] + "-01"].copy()
    market_service.publish_extended(before, 0, None)
    earlier = get(client, FORECAST, admin, **OPTIONS)
    assert earlier["history_values"] == complete["history_values"][:-3]
    assert earlier["forecast_labels"] == complete["history_labels"][-3:]
    assert earlier["peer_inputs"]["fit"] == complete["peer_inputs"]["validation"]
    # 目标车型的历史足够，但只有一个车系时应明确拒绝，不能复用上一版本的标定。
    market_service.publish_extended(before.loc[before.vehicle.eq("Model Y")].copy(), 0, None)
    missing = client.get(FORECAST, headers=admin, params=OPTIONS)
    assert missing.status_code == 409 and "车群" in missing.json()["detail"]


def test_peer_report_public_exports_private_inputs_and_replay(
    client, admin, register_login, monkeypatch
):
    _, viewer = register_login()
    pred = get(client, FORECAST, admin, **OPTIONS)
    body = {**OPTIONS, "expected_digest": pred["version_digest"]}
    assert client.get(STUDY, params={"study": "peer"}, headers=viewer).status_code == 403
    assert client.get(FORECAST, headers=viewer, params=OPTIONS).status_code == 403
    assert client.post(CREATE, headers=viewer, json=body).status_code == 403
    created = client.post(CREATE, headers=admin, json=body)
    assert created.status_code == 200, created.text
    rid = created.json()["id"]
    path = f"{RUNS}/{rid}"
    report = get(client, path, admin)
    single = report["result"]["single"]
    assert all(single[key] == value for key, value in pred.items())
    context = single["peer_inputs"]
    assert report["config"]["parameters"]["preset"] == context["parameters"]
    assert report["config"]["input_digest"] == snapshot_digest(
        {
            "labels": single["history_labels"],
            "sales": single["history_values"],
            "observations": single["observations"],
            "peer_inputs": context,
        }
    )
    for suffix in ("", "/report.pdf", "/report.md", "/export.xlsx"):
        assert client.get(path + suffix, headers=viewer).status_code == 404
    client.patch(
        f"/api/admin/forecast-runs/{rid}/publish", headers=admin, json={"published": True}
    ).raise_for_status()
    assert client.post(path + "/rerun", headers=viewer).status_code == 403
    public = get(client, path, viewer)
    assert public["result"]["single"]["forecast_values"] == pred["forecast_values"]
    assert not public["can_rerun"]
    for endpoint in (path, RUNS, RUNS + "?compact=true"):
        reply = client.get(endpoint, headers=viewer)
        assert reply.status_code == 200 and OPTIONS["algorithm"] in reply.text
        verify_public(reply.text, context)

    md = client.get(path + "/report.md", headers=viewer).text
    pdf = client.get(path + "/report.pdf", headers=viewer)
    text = "".join(page.extract_text() for page in PdfReader(BytesIO(pdf.content)).pages)
    xlsx = client.get(path + "/export.xlsx", headers=viewer)
    book = openpyxl.load_workbook(BytesIO(xlsx.content))
    assert len(getattr(book["预测报告"], "_charts", ())) == 1
    monthly = list(book["月度销量"].values)
    assert [r[1] for r in monthly[1:-3]] == pred["history_values"]
    assert [r[:3] for r in monthly[-3:]] == [
        (month, None, value)
        for month, value in zip(pred["forecast_labels"], pred["forecast_values"], strict=True)
    ]
    assert list(book["验证指标"].values)[1] == tuple(pred["metrics"][key] for key in METRICS)
    cells = " ".join(str(v) for sheet in book for row in sheet.values for v in row)
    for output in (md, text, cells):
        assert OPTIONS["algorithm"] in output and "Model Y" in output
        verify_public(output, context)
    assert all(str(value) in md for value in pred["forecast_values"])

    def unexpected(*args, **kwargs):
        pytest.fail("归档重跑必须仅依赖当时的连续销量和两次标定结果")

    for module in (experiment_service, forecast_service):
        monkeypatch.setattr(module, "current_snapshot", unexpected)
    for name in ("inputs", "calibration", "calibrate", "filtered_sales"):
        monkeypatch.setattr(peer_forecast, name, unexpected)
    other = {**admin, "X-NEV-Version": "baseline"}
    replay = client.post(path + "/rerun", headers=other)
    assert replay.status_code == 200, replay.text
    child = get(client, f"{RUNS}/{replay.json()['id']}", other)
    assert child["parent_id"] == rid and child["status"] == "private"
    assert child["config"]["input_digest"] == report["config"]["input_digest"]
    for key in ("peer_inputs", "version_digest", "forecast_values", "metrics"):
        assert child["result"]["single"][key] == single[key]
    with db_conn() as db:
        db.execute(
            "UPDATE forecast_runs SET result_json=json_set(result_json,'$.single.peer_inputs.fit.factors[0]',0.5) WHERE id=?",
            (rid,),
        )
    assert client.post(path + "/rerun", headers=admin).status_code == 409


def verify_public(text, context):
    assert "peer_inputs" not in text and "sample_digest" not in text
    for calibration in (context["fit"], context["validation"]):
        assert calibration["sample_digest"] not in text
        assert all(str(value) not in text for value in calibration["factors"])


def test_peer_requires_explicit_scope_and_rejects_client_calibration(client, admin):
    digest = get(client, "/api/versions", admin)["extended_digest"]
    for override in (
        {"horizon": 1},
        {"horizon": 6},
        {"horizon": 12},
        {"energy_type": "纯电动"},
        {"energy_type": "全部能源类型"},
        {"energy_type": ""},
    ):
        params = {**OPTIONS, **override}
        if not params["energy_type"]:
            del params["energy_type"]
        result = client.get(FORECAST, params=params, headers=admin)
        assert result.status_code == 400 and "新能源汽车" in result.json()["detail"]
        assert (
            client.post(
                CREATE, json={**params, "expected_digest": digest}, headers=admin
            ).status_code
            == 400
        )
    for override, status in (({"peer_inputs": {}}, 422), ({"expected_digest": "0" * 64}, 409)):
        body = {**OPTIONS, "expected_digest": digest, **override}
        assert client.post(CREATE, json=body, headers=admin).status_code == status
    assert get(client, RUNS, admin)["total"] == 0


def test_peer_requires_17_months_to_fit_and_20_to_score(client, admin):
    for vehicle, months in (
        ("零跑B01", 16),
        ("小米YU7", 17),
        ("firefly萤火虫", 19),
        ("铂智3X", 20),
    ):
        params = {**OPTIONS, "vehicle": vehicle}
        history = get(
            client,
            FORECAST + "/history",
            admin,
            vehicle=vehicle,
            energy_type=OPTIONS["energy_type"],
        )
        assert history["history_months"] == months and not history["stale"]
        result = client.get(FORECAST, params=params, headers=admin)
        if months < 17:
            assert result.status_code == 400 and "17" in result.json()["detail"]
            continue
        assert result.status_code == 200, result.text
        pred = result.json()
        assert len(pred["forecast_values"]) == 3
        assert (pred["peer_inputs"]["validation"] is None) == (months < 20)
        assert (pred["metrics"] is None) == (months < 20)
        if months == 17:
            compare = get(
                client,
                ROLLING,
                admin,
                vehicle=vehicle,
                energy_type=OPTIONS["energy_type"],
                horizon=3,
            )
            holdout = next(p["holdout"] for p in compare["periods"] if p["horizon"] == 3)
            assert "20" in holdout["peer_note"] and "peer" not in holdout["metrics"]


def test_peer_archive_access_and_strict_selection(client, admin, register_login):
    from backend.services import recommendation_study as archive

    params = {"study": "peer"}
    _, viewer = register_login()
    assert client.get(STUDY, params=params).status_code == 401
    assert client.get(STUDY, params=params, headers=viewer).status_code == 403

    credentials = {"username": "peer_analyst", "password": "TestPass123"}
    uid = client.post("/api/auth/register", json=credentials).json()["user_id"]
    client.patch(
        f"/api/admin/users/{uid}", json={"role": "analyst"}, headers=admin
    ).raise_for_status()
    token = client.post("/api/auth/login", json=credentials).json()["token"]
    analyst = {"Authorization": "Bearer " + token, "X-NEV-Version": "baseline"}
    original = archive.PEER_STUDY.read_bytes()
    for headers in (admin, analyst):
        response = client.get(STUDY, params=params, headers=headers)
        assert response.status_code == 200 and response.content == original
        assert response.headers["content-type"] == "application/json"
        assert {"private", "no-store"} <= set(response.headers["cache-control"].split(", "))
    for invalid in ("", "Peer", "unknown"):
        response = client.get(STUDY, params={"study": invalid}, headers=admin)
        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"] == ["query", "study"]


def test_peer_archive_failure_is_isolated_from_original_studies(
    client, admin, register_login, monkeypatch, tmp_path
):
    from backend.services import recommendation_study as archive

    _, viewer = register_login()
    peer = archive.PEER_STUDY.read_bytes()
    rolling = archive.ROLLING_STUDY.read_bytes()
    fixed = archive.STUDY.read_bytes()
    params = {"study": "peer"}
    copy = tmp_path / "peer.json"
    # 不移动或改写随包档案。缺档和摘要错误均只发生在临时目录。
    with monkeypatch.context() as patch:
        patch.setattr(archive, "PEER_STUDY", copy)
        missing = client.get(STUDY, params=params, headers=admin)
        assert missing.status_code == 503 and "缺少" in missing.json()["detail"]
        copy.write_bytes(peer + b" ")  # JSON 仍可解析，逐字节摘要已变化。
        damaged = client.get(STUDY, params=params, headers=admin)
        assert damaged.status_code == 409 and "摘要" in damaged.json()["detail"]
        assert client.get(STUDY, params=params, headers=viewer).status_code == 403
        assert client.get(STUDY, headers=admin).content == rolling
        assert client.get(STUDY, params={"study": "rolling"}, headers=admin).content == rolling
        assert client.get(ROLLING + "/study", headers=admin).content == fixed
    assert client.get(STUDY, params=params, headers=admin).content == peer
    assert archive.PEER_STUDY.read_bytes() == peer
    assert archive.ROLLING_STUDY.read_bytes() == rolling
    assert archive.STUDY.read_bytes() == fixed
