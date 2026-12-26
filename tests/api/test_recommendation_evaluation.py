"""复核固定时点实验、留出期隔离及失败模型的归档边界。"""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from backend.domain import forecasting
from backend.domain.forecasting.algorithms import _converged
from backend.services import model_recommendation as rec
from backend.services import recommendation_study as study
from scripts.audit import recommendation_study as audit

STUDY_URL = "/api/forecast/recommendation/study"
INPUT = {"vehicle": "Model Y", "horizon": 3, "algorithm": "移动平均", "energy_type": "新能源汽车"}


def test_no_outcome_information_reaches_selector(client, register_login, monkeypatch):
    _, admin = register_login(admin=True)
    source = client.get(
        "/api/forecast/history", params={"vehicle": "Model Y"}, headers=admin
    ).json()
    values = tuple(source["history_values"])
    labels = source["history_labels"]
    monkeypatch.setattr(forecasting, "ALGORITHM_NAMES", ["季节性朴素", "移动平均"])
    original = forecasting._predict_named
    seen = []

    def audited(train, *args):
        seen.append(train.tolist())
        return original(train, *args)

    monkeypatch.setattr(forecasting, "_predict_named", audited)
    for h in rec.HORIZONS:
        seen.clear()
        a = rec._holdout(values, labels, h, "test-a")
        # 更换所有待检验销量和缓存键，要求重新拟合，且封存预测完全不变。
        b = rec._holdout(values[:-h] + (10**6,) * h, labels, h, "test-b")
        assert seen and all(len(v) <= len(values) - h and v == list(values[: len(v)]) for v in seen)
        assert a["predictions"] == b["predictions"] and a["algorithm"] == b["algorithm"]
        assert a["metrics"] != b["metrics"]
        assert a["predictions"]["seasonal"] == list(values[-h - 12 : -12])
        assert a["predictions"]["average"] == pytest.approx([sum(values[-h - 3 : -h]) / 3] * h)
        n = h + max(12, 8 + 2 * h) - 1
        assert list(rec._holdout(values[:n], labels[:n], h, "short")) == ["reason"]
    rec._fit.cache_clear()


def test_nonconvergence_and_incomplete_forecasts_never_published(
    client, register_login, monkeypatch
):
    _, admin = register_login(admin=True)
    history = client.get(
        "/api/forecast/history", params={"vehicle": "Model Y"}, headers=admin
    ).json()
    payload = {**INPUT, "expected_digest": history["version_digest"]}
    assert not _converged(SimpleNamespace(mle_retvals={"success": False}))
    assert not _converged(SimpleNamespace(mle_retvals={"converged": False}))
    assert _converged(SimpleNamespace(mle_retvals={"success": True}))
    original = forecasting._predict_named

    def failed(train, steps, name, issues):
        if len(train) <= limit:
            issues.append("拟合未收敛")
        return original(train, steps, name, issues)

    limit = history["history_months"]
    monkeypatch.setattr(forecasting, "_predict_named", failed)
    response = client.get("/api/forecast", params=INPUT, headers=admin)
    assert response.status_code == 409 and "未收敛" in response.text
    assert client.post("/api/forecast/reports", json=payload, headers=admin).status_code == 409
    limit -= 1
    ok = client.get("/api/forecast", params=INPUT, headers=admin)
    assert ok.status_code == 200 and ok.json()["metrics"] is None
    assert len(ok.json()["forecast_values"]) == 3

    def invalid(*args):
        if values is None:
            raise RuntimeError("/private/path")
        return values

    monkeypatch.setattr(forecasting, "_predict_named", invalid)
    for values in ([0, 1], [np.inf, 0, 1], [0, np.nan, 1], None):
        r = client.post("/api/forecast/reports", json=payload, headers=admin)
        assert r.status_code == 400 and "/private" not in r.text
    assert (
        client.get("/api/forecast-runs?kind=single&compact=true", headers=admin).json()["total"]
        == 0
    )


def test_study_authentication_and_corruption(client, register_login, monkeypatch, tmp_path):
    _, admin = register_login(admin=True)
    _, viewer = register_login()
    assert client.get(STUDY_URL).status_code == 401
    assert client.get(STUDY_URL, headers=viewer).status_code == 403
    result = client.get(STUDY_URL, headers=admin)
    assert result.status_code == 200 and result.content == study.STUDY.read_bytes()
    assert "no-store" in result.headers["cache-control"]
    monkeypatch.setattr(study, "STUDY", tmp_path / "study.json")
    assert client.get(STUDY_URL, headers=admin).status_code == 503
    study.STUDY.write_bytes(result.content + b" ")
    assert client.get(STUDY_URL, headers=admin).status_code == 409


def test_rebuild_denominator_sources_baselines_and_scores_from_archive():
    doc = json.loads(study.read_study())
    _, excluded, sample = audit.cohort()
    assert doc["rejected"] == excluded == {"short": 166, "stale": 304, "ambiguous": 2}
    assert len(sample) == 176
    replay = audit.verify_archive()
    assert replay["frozen_digest"] == doc["frozen_digest"]
    assert replay["summary"] == doc["summary"]
    stable = replay["without_may_changes"]
    assert stable["counts"]["paired"] == 150
    assert stable["pooled"]["selected"]["mae"] == 1184.056
    assert stable["pooled"]["average"]["mae"] == 873.652
    for x, r in zip(sample, doc["records"], strict=True):
        assert x["vehicle"] == r["vehicle"] and x["maker"] == r["maker"]
        assert r["train_end"] == x["months"][-1] == doc["cutoff"] < min(doc["test_months"])
        assert r["folds"] == 3
        if r["predictions"]:
            assert r["predictions"]["seasonal"] == x["values"][-12:-9]
            assert r["predictions"]["average"] == pytest.approx([sum(x["values"][-3:]) / 3] * 3)
    assert doc["summary"]["counts"] == {"paired": 158, "unavailable": 1, "unmatched": 17}
    paired = [r for r in doc["records"] if r["status"] == "paired"]
    for key in audit.METHODS:
        errors = [
            abs(p - a)
            for r in paired
            for p, a in zip(r["predictions"][key], r["actual"], strict=True)
        ]
        assert len(errors) == 474
        metrics = doc["summary"]["pooled"][key]
        assert metrics["mae"] == round(sum(errors) / len(errors), 3)
        assert metrics["wape"] == round(
            100 * sum(errors) / sum(sum(r["actual"]) for r in paired), 3
        )
