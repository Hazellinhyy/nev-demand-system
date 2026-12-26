"""用隔离账号、真实版本与历史销量复算推荐，检查短样本、权限与失败边界。"""

import math
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Barrier

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.routers.auth import router as auth_router
from backend.api.routers.forecast import router as forecast_router
from backend.api.routers.recommendation import router
from backend.core import singleflight
from backend.core.version_context import version_scope_middleware
from backend.domain import forecasting
from backend.services import auth_service
from backend.services import model_recommendation as rec

URL = "/api/forecast/recommendation"
PARAMS = {"vehicle": "Model Y", "energy_type": "新能源汽车", "horizon": 6}


@pytest.fixture
def api(isolated_local_db):
    app = FastAPI()
    app.middleware("http")(version_scope_middleware)
    for endpoint in (auth_router, forecast_router, router):
        app.include_router(endpoint)
    rec._fit.cache_clear()
    yield TestClient(app, headers={"X-NEV-Version": "extended"})
    rec._fit.cache_clear()


def login(api, *, admin=True):
    credentials = {"username": "review_admin" if admin else "viewer", "password": "TestPass123"}
    if admin:
        auth_service.initialize_admin(**credentials)
    else:
        assert api.post("/api/auth/register", json=credentials).status_code == 200
    result = api.post("/api/auth/login", json=credentials)
    assert result.status_code == 200
    api.headers["Authorization"] = "Bearer " + result.json()["token"]


def test_access_and_input_checks(api):
    assert api.get(URL, params=PARAMS).status_code == 401
    login(api, admin=False)
    assert api.get(URL, params=PARAMS).status_code == 403
    login(api)
    for invalid in [0, 2, 5, 13]:
        assert api.get(URL, params={**PARAMS, "horizon": invalid}).status_code == 422
    assert api.get(URL, params={"vehicle": "UnknownModel1234"}).status_code == 404
    assert api.get(URL, params={**PARAMS, "energy_type": "增程式"}).status_code == 404


def _check_metrics(row):
    points = row["points"]
    errors = [abs(p["error"]) for p in points]
    count = len(errors)
    ratios = [abs(p["error"]) / p["actual"] for p in points if p["actual"]]
    symmetric = [abs(p["error"]) / (abs(p["actual"]) + abs(p["predicted"]) + 1e-9) for p in points]
    assert row["mae"] == round(sum(errors) / count, 3)
    assert row["rmse"] == round(math.sqrt(sum(e**2 for e in errors) / count), 3)
    assert row["mape"] == (round(100 * sum(ratios) / len(ratios), 3) if ratios else None)
    assert row["smape"] == round(200 * sum(symmetric) / count, 3)


def test_real_rolling_windows_metrics_and_reusable_model(api):
    login(api)
    response = api.get(URL, params=PARAMS)
    assert response.status_code == 200, response.text[:300]
    body = response.json()
    assert body["version_key"] == "extended" and body["history_months"] == 69
    assert body["algorithm"] in forecasting.ALGORITHM_NAMES
    single = api.get("/api/forecast", params={**PARAMS, "algorithm": body["algorithm"]}).json()
    assert single["algorithm"] == body["algorithm"] == single["model"]
    assert single["version_digest"] == body["version_digest"]
    labels, values = single["history_labels"], single["history_values"]
    assert body["volatility_pct"] == round(float(np.std(values) / np.mean(values)) * 100, 3)
    assert body["seasonality"] == round(float(np.corrcoef(values[12:], values[:-12])[0, 1]), 4)
    assert [p["horizon"] for p in body["periods"]] == [1, 3, 6, 12]
    for period in body["periods"]:
        h = period["horizon"]
        assert period["folds"] == 3
        holdout = period["holdout"]
        if holdout["algorithm"]:
            assert holdout["train_end"] == labels[-h - 1]
            assert holdout["months"] == labels[-h:]
            assert holdout["actual"] == values[-h:]
            assert holdout["predictions"]["seasonal"] == values[-h - 12 : -12]
            assert holdout["predictions"]["average"] == pytest.approx(
                [sum(values[-h - 3 : -h]) / 3] * h
            )
            for key, forecast in holdout["predictions"].items():
                _check_metrics(
                    {
                        **holdout["metrics"][key],
                        "points": [
                            {"actual": a, "predicted": p, "error": p - a}
                            for a, p in zip(values[-h:], forecast, strict=True)
                        ],
                    }
                )
        else:
            assert holdout["reason"] and not holdout["predictions"] and not holdout["metrics"]
        train = values[: -3 * h]
        cv = round(float(np.std(train) / np.mean(train)) * 100, 3)
        metric = period["metric"]
        assert period["volatility_pct"] == cv and metric == ("mae" if cv >= 50 else "rmse")
        results = {r["algorithm"]: r for r in period["results"]}
        assert set(results) == set(forecasting.ALGORITHM_NAMES)
        winner = results[period["best_algorithm"]]
        assert winner["status"] == "成功"
        assert winner[metric] == min(r[metric] for r in results.values() if r["status"] == "成功")
        if h == body["horizon"]:
            assert period["recommended_algorithm"] == body["algorithm"]
            assert period["recommendation_note"]
            assert results[body["algorithm"]]["status"] == "成功"
        for name, row in results.items():
            if row["status"] != "成功":
                assert row["reason"]
            if row["status"] in {"计算失败", "样本不足"}:
                assert not row["points"] and row["rmse"] is None
                continue
            points = row["points"]
            assert len(points) == 3 * h
            assert [p["month"] for p in points] == labels[-3 * h :]
            for i, p in enumerate(points):
                fold, ahead = divmod(i, h)
                start = len(values) - (3 - fold) * h
                assert p["fold"] == fold + 1
                assert p["train_start"] == labels[0]
                assert p["train_end"] == labels[start - 1] < p["month"]
                assert p["actual"] == values[start + ahead]
                assert p["error"] == p["predicted"] - p["actual"]
                if name == "移动平均":
                    assert p["predicted"] == pytest.approx(sum(values[start - 3 : start]) / 3)
                if name == "季节性朴素":
                    assert p["predicted"] == values[start - 12 + ahead]
            _check_metrics(row)
    hits = rec._fit.cache_info().hits
    rerun = api.get(URL, params={**PARAMS, "horizon": 1}).json()
    assert rerun["periods"] == body["periods"]
    assert rec._fit.cache_info().hits > hits


def test_version_isolation_stale_and_failures(api, monkeypatch):
    login(api)
    # 仍执行现有算法，限制候选集合以验证异常不会冒充成功，也不会污染其他模型。
    monkeypatch.setattr(forecasting, "ALGORITHM_NAMES", ["季节性朴素", "移动平均", "ARIMA"])
    original = forecasting._predict_named
    seen = []

    def audited(train, steps, name, issues):
        seen.append((name, len(train), steps))
        if name == "ARIMA":
            raise ValueError("private/path/to/estimator")
        if name == "季节性朴素":
            issues.append("拟合未收敛")
        return original(train, steps, name, issues)

    monkeypatch.setattr(forecasting, "_predict_named", audited)
    base = api.get(URL, params=PARAMS, headers={"X-NEV-Version": "baseline"}).json()
    assert base["algorithm"] == "移动平均"
    assert base["version_key"] == "baseline" and base["last_observation"] == "2026-05"
    assert "private/path" not in str(base)
    for period in base["periods"]:
        naive, average, arima = period["results"]
        assert naive["status"] == "未收敛" and naive["points"]
        assert average["status"] == "成功" and period["best_algorithm"] == "移动平均"
        assert arima["status"] == "计算失败" and arima["rmse"] is None
    # 更换数据版本时，即使某折的历史前缀相同也必须独立拟合。
    seen.clear()
    current = api.get(URL, params=PARAMS).json()
    assert current["version_digest"] != base["version_digest"]
    assert current["version_key"] == "extended" and current["last_observation"] == "2026-10"
    assert seen and current["history_months"] != base["history_months"]
    seen.clear()
    stale = api.get(URL, params={**PARAMS, "vehicle": "哪吒U"}).json()
    assert stale["stale"] and stale["algorithm"] is None and "历史回测" in stale["reason"]
    assert all(n < stale["history_months"] for _, n, _ in seen)
    assert stale["periods"][0]["best_algorithm"] == "移动平均"
    longest = stale["periods"][-1]
    assert longest["folds"] == 0 and not longest["best_algorithm"]
    assert all(r["status"] == "样本不足" and not r["points"] for r in longest["results"])


def test_short_or_constant_history():
    assert rec._origins(9, 1) == []
    assert rec._origins(10, 1) == [8, 9]
    assert rec._origins(32, 12) == [8, 20]
    assert rec._profile(np.zeros(24)) == {"seasonality": None, "volatility_pct": None}
    assert rec._profile(np.ones(24)) == {"seasonality": None, "volatility_pct": 0}


@pytest.mark.parametrize("fail", [False, True])
def test_simultaneous_window_fits_share_one_attempt(api, monkeypatch, fail):
    snapshot = rec.current_snapshot()
    history = rec.capture_history("Model Y", "新能源汽车", snapshot)[1]
    train = tuple(map(float, history.iloc[:-3]))
    key = (snapshot.version_digest, "移动平均", train, 3)
    original = forecasting._predict_named
    workers = 8
    ready = Barrier(workers)
    calls = []

    class WaitingFuture(Future):
        def result(self, timeout=None):
            # 所有请求进入同一次拟合后才放行，避免依赖机器速度或 sleep。
            ready.wait(timeout=10)
            return super().result(timeout=10)

    def predict(*args):
        calls.append(1)
        ready.wait(timeout=10)
        if fail:
            raise ValueError("本次拟合失败")
        return original(*args)

    monkeypatch.setattr(singleflight, "Future", WaitingFuture)
    monkeypatch.setattr(forecasting, "_predict_named", predict)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = [pool.submit(rec._fit, *key) for _ in range(workers)]
        for job in jobs:
            if fail:
                with pytest.raises(ValueError, match="本次拟合失败"):
                    job.result(timeout=15)
            else:
                assert job.result(timeout=15) == jobs[0].result()
    assert len(calls) == 1
    assert rec._fit.cache_info().currsize == int(not fail)
    monkeypatch.setattr(forecasting, "_predict_named", original)
    values, issues = rec._fit(*key)
    assert not issues and values == pytest.approx([sum(train[-3:]) / 3] * 3)
    assert rec._fit.cache_info().hits == int(not fail)


def test_distinct_fit_inputs_can_run_in_parallel(api, monkeypatch):
    snapshot = rec.current_snapshot()
    train = tuple(map(float, rec.capture_history("Model Y", "新能源汽车", snapshot)[1]))
    digest = snapshot.version_digest
    keys = [
        (digest, "移动平均", train, 3),
        ("other-version", "移动平均", train, 3),
        (digest, "移动平均", train[:-1], 3),
        (digest, "季节性朴素", train, 3),
        (digest, "移动平均", train, 6),
    ]
    ready = Barrier(len(keys))
    original = forecasting._predict_named

    def predict(*args):
        ready.wait(timeout=10)
        return original(*args)

    monkeypatch.setattr(forecasting, "_predict_named", predict)
    with ThreadPoolExecutor(max_workers=len(keys)) as pool:
        jobs = [pool.submit(rec._fit, *key) for key in keys]
        for (_, name, values, steps), job in zip(keys, jobs, strict=True):
            predictions, issues = job.result(timeout=15)
            assert not issues
            assert predictions == pytest.approx(original(np.asarray(values), steps, name))
    assert rec._fit.cache_info().currsize == len(keys)
