"""以随包销量检查短序列实际执行的模型、SARIMA 参数初始化和报告一致性。"""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np
import pytest
from statsmodels.tsa.statespace.sarimax import SARIMAX

from backend.domain import forecasting
from backend.domain.forecasting import algorithms
from backend.domain.forecasting.registry import PRESETS, WEIGHTED
from backend.services import experiment_service, model_recommendation
from backend.services import forecast_service as forecasts


@pytest.mark.filterwarnings("error:Too few observations to estimate starting parameters")
def test_sarima_explicit_start_matches_previous_estimator():
    """比较原库自行回退和显式初值，并对照完整拟合。参考分支明确要求观察到原警告。"""
    values = forecasts._series_for_vehicle("Model Y", "新能源汽车").to_numpy()
    _, params, fit = PRESETS["SARIMA"]
    for size in range(36, 50):
        train = values[:size]
        reference = SARIMAX(train, **params)
        with pytest.warns(Warning, match="Too few observations .*seasonal ARMA"):
            previous = reference.start_params
        np.testing.assert_array_equal(algorithms._sarima_start_params(train), previous)
    assert algorithms._sarima_start_params(values[:50]) is None

    def check_size(size):
        train = values[:size]
        model = SARIMAX(train, **params)
        if size < 50:
            with pytest.warns(Warning, match="Too few observations .*seasonal ARMA"):
                previous = model.fit(**fit, warn_convergence=False)
        else:
            previous = model.fit(**fit, warn_convergence=False)
        assert algorithms.is_fitted_model(previous)
        expected = np.maximum(0, np.asarray(previous.forecast(3), dtype=float))
        issues = []
        actual = algorithms._predict_named(train, 3, "SARIMA", issues)
        assert bool(issues) == (not previous.mle_retvals["converged"])
        np.testing.assert_allclose(actual, expected, rtol=1e-9, atol=1e-7)
        return previous.mle_retvals["converged"], expected

    limits = (36, 45, 49, 50)
    # 先独立取参考值，再并发调用生产路径，避免使用线程共享的警告过滤器影响断言。
    checks = [check_size(size) for size in limits]
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(algorithms.fit_forecast, values[:size], 3) for size in limits]
        for job, (converged, expected) in zip(jobs, checks, strict=True):
            prediction, name, _ = job.result()
            if converged:
                assert name.startswith("SARIMA")
                np.testing.assert_allclose(prediction, expected, rtol=1e-9, atol=1e-7)
            else:
                assert not name.startswith("SARIMA")


def test_unknown_optimizer_status_is_not_success():
    assert not algorithms._converged(SimpleNamespace(mle_retvals={}))
    assert not algorithms._converged(SimpleNamespace())
    assert not algorithms._converged(SimpleNamespace(mle_retvals={"converged": "False"}))
    assert algorithms._converged(SimpleNamespace(mle_retvals={"success": np.bool_(True)}))
    assert not algorithms._converged(
        SimpleNamespace(mle_retvals={"converged": False, "success": True})
    )


@pytest.mark.parametrize(
    ("vehicle", "algorithm", "expected", "validation"),
    [
        ("日产N6", "季节性朴素", "历史均值", "历史均值"),
        ("岚图泰山", "季节性朴素", "季节性朴素", "历史均值"),
        ("享界S9T", WEIGHTED, "近三月加权均值", "近三月加权均值"),
        ("乐道L90", WEIGHTED, WEIGHTED, "近三月加权均值"),
    ],
)
def test_short_history_reports_actual_strategy(
    client, register_login, vehicle, algorithm, expected, validation
):
    _, headers = register_login(admin=True)
    headers["X-NEV-Version"] = "extended"
    scope = {"vehicle": vehicle, "energy_type": "新能源汽车", "horizon": 3, "algorithm": algorithm}
    res = client.get("/api/forecast", headers=headers, params=scope)
    assert res.status_code == 200, res.text
    single = res.json()
    assert single["algorithm"] == algorithm
    assert single["model"].startswith(expected)
    assert single["metrics"]["validation_model"].startswith(validation)
    history = single["history_values"]
    if expected == "历史均值":
        assert single["forecast_values"] == [round(sum(history) / len(history))] * 3
    if expected == "近三月加权均值":
        level = (history[-3] + 2 * history[-2] + 3 * history[-1]) / 6
        assert single["forecast_values"] == [round(level)] * 3
    if expected != algorithm:
        assert expected in single["note"]
    result = client.post(
        "/api/forecast/reports",
        headers=headers,
        json={**scope, "expected_digest": single["version_digest"]},
    )
    assert result.status_code == 200, result.text
    path = f"/api/forecast-runs/{result.json()['id']}"
    archived = client.get(path, headers=headers).json()["result"]["single"]
    assert archived["model"] == single["model"] and archived["metrics"] == single["metrics"]
    assert algorithm in archived["selection_note"]
    replay = client.post(path + "/rerun", headers=headers).json()["id"]
    child = client.get(f"/api/forecast-runs/{replay}", headers=headers).json()["result"]["single"]
    for k in ("forecast_values", "model", "metrics", "algorithm"):
        assert child[k] == single[k]


def test_unrepresentable_prediction_fails_only_the_diverging_model(
    client, register_login, monkeypatch
):
    """用真实历史运行移动平均，另向一个候选注入发散故障。"""
    _, headers = register_login(admin=True)
    headers["X-NEV-Version"] = "extended"
    params = {"vehicle": "Model Y", "energy_type": "新能源汽车", "horizon": 3}
    names = ["ARIMA", "移动平均"]
    monkeypatch.setattr(forecasting, "ALGORITHM_NAMES", names)
    monkeypatch.setattr(experiment_service, "ALGORITHM_NAMES", names)
    original = forecasting._predict_named

    def diverging_model(train, steps, name, issues):
        if name == "ARIMA":
            return np.full(steps, 1e200)
        return original(train, steps, name, issues)

    monkeypatch.setattr(forecasting, "_predict_named", diverging_model)
    rejected = client.get("/api/forecast", headers=headers, params={**params, "algorithm": "ARIMA"})
    assert rejected.status_code == 409 and "整数范围" in rejected.json()["detail"]

    comparison = client.get("/api/compare", headers=headers, params=params).json()
    assert comparison["best_by_rmse"] == "移动平均"
    failed, success = comparison["results"]
    assert "整数范围" in failed["reason"] and failed["rmse"] is None and not failed["forecast"]
    assert success["status"] == "成功" and success["rmse"] is not None
    saved = client.post("/api/forecast-runs", headers=headers, json={"comparison": comparison})
    assert saved.status_code == 200, saved.text

    model_recommendation._fit.cache_clear()
    try:
        recommendation = client.get("/api/forecast/recommendation", headers=headers, params=params)
        assert recommendation.json()["algorithm"] == "移动平均"
        for period in recommendation.json()["periods"]:
            failed, success = period["results"]
            assert "整数范围" in failed["reason"] and not failed["points"]
            assert success["status"] == "成功" and success["points"]
    finally:
        model_recommendation._fit.cache_clear()


def test_safe_integer_limit_precedes_rounding_and_clipping():
    limit = 2**53 - 1
    np.testing.assert_array_equal(algorithms.checked_forecast([limit, -1], 2), [limit, 0])
    for value in (limit + 1, -limit - 1):
        with pytest.raises(algorithms.ForecastRangeError):
            algorithms.checked_forecast([value], 1)
