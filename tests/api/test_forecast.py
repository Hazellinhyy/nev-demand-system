from backend.domain import forecasting
from backend.services import forecast_service
from backend.services import market_service as market


def test_monthly_sum_in_list_and_model():
    n = "大众ID.7 VIZZION"
    r = market.get_vehicles(n, "新能源汽车", 10)["items"][0]
    assert r["latest_month"] == "2026-05"
    assert r["latest_sales"] == forecast_service._series_for_vehicle(n, "新能源汽车").iloc[-1] == 1


def test_stale_series_has_backtest_only_and_validated_exports(monkeypatch, client, register_login):
    import io

    import numpy as np
    import openpyxl

    _, admin = register_login(admin=True)
    opt = dict(vehicle="哪吒U", energy_type="新能源汽车", horizon=6)
    res = client.get("/api/forecast", params=opt, headers=admin)
    assert res.status_code == 409 and "2023-10" in res.json()["detail"]
    # 仅验证时间协议。真实八算法用 benchmark.py 和浏览器另跑。
    monkeypatch.setattr(
        forecasting, "_predict_named", lambda values, steps, name, issues: np.ones(steps)
    )
    comp = client.get("/api/compare", params=opt, headers=admin).json()
    assert comp["mode"] == "历史回测" and not comp["forecast_labels"]
    assert all(not r["forecast"] and r["validation_forecast"] for r in comp["results"])
    payload = dict(
        **opt,
        comparison=comp,
        algorithm=comp["best_by_rmse"],
        metrics=comp["results"][0],
    )
    assert client.post("/api/forecast-runs", json=payload, headers=admin).status_code == 200
    comp["forecast_labels"] = ["2023-11"]
    assert client.post("/api/forecast-runs", json=payload, headers=admin).status_code == 409
    x = client.get("/api/experiment/export.xlsx", params=opt, headers=admin)
    book = openpyxl.load_workbook(io.BytesIO(x.content))
    assert (
        "回测明细" in book.sheetnames
        and "预测月份" not in book.sheetnames
        and "样本外推" not in book.sheetnames
    )
    assert book["实验条件"]["B2"].value == "历史回测"
    text = client.get("/api/experiment/report.md", params=opt, headers=admin).content.decode(
        "utf-8-sig"
    )
    assert (
        "无外推区间" in text
        and "2023-10" in text
        and "## 未来预测" not in text
        and "## 样本外推" not in text
    )
    assert book["销量与能源依据"].max_row == 32


def test_forecast_uses_replaced_estimator(monkeypatch, client, register_login):
    _, headers = register_login(admin=True)
    calls = []
    original = forecasting.fit_forecast

    def recording_estimator(values, horizon):
        calls.append((len(values), horizon))
        return original(values, horizon)

    monkeypatch.setattr(forecasting, "fit_forecast", recording_estimator)
    result = client.get(
        "/api/forecast",
        params={"vehicle": "Model Y", "energy_type": "新能源汽车", "horizon": 3},
        headers={**headers, "X-NEV-Version": "extended"},
    )
    assert result.status_code == 200
    assert calls == [(69, 3)]
    assert result.json()["forecast_labels"] == ["2026-11", "2026-12", "2027-01"]


def test_history_reads_series_without_fitting(monkeypatch, client, register_login):
    _, headers = register_login(admin=True)

    def forbidden(*args, **kwargs):
        raise AssertionError("历史查询不应拟合模型")

    monkeypatch.setattr(forecasting, "fit_forecast", forbidden)
    monkeypatch.setattr(forecasting, "_predict_named", forbidden)
    assert client.get("/api/forecast/history", params={"vehicle": "Model Y"}).status_code == 401
    result = client.get(
        "/api/forecast/history",
        params={"vehicle": "Model Y", "energy_type": "新能源汽车"},
        headers={**headers, "X-NEV-Version": "extended"},
    )
    assert result.status_code == 200
    body = result.json()
    assert body["history_months"] == len(body["history_values"]) == len(body["history_labels"])
    assert body["history_labels"][-1] == body["last_observation"] == "2026-10"
    assert body["version_key"] == "extended" and body["maker"] == "特斯拉中国"
    assert body["history_values"] == [row["销量"] for row in body["observations"]]
    assert (
        client.get(
            "/api/forecast/history", params={"vehicle": "UnknownModel1234"}, headers=headers
        ).status_code
        == 404
    )


def test_named_algorithm_forecasts_with_same_models_as_comparison(client, register_login):
    _, headers = register_login(admin=True)
    headers = {**headers, "X-NEV-Version": "extended"}
    params = {"vehicle": "Model Y", "energy_type": "新能源汽车", "horizon": 6}
    automatic = client.get("/api/forecast", params=params, headers=headers).json()
    assert automatic["algorithm"] is None
    assert automatic["model"] == "SARIMA(1,1,1)(1,1,1,12)"
    assert automatic["metrics"]["train_months"] == 57 and automatic["metrics"]["smape"] > 0
    assert automatic["note"].find("不提供预测区间") > 0

    comparison = client.get("/api/compare", params=params, headers=headers).json()
    best = comparison["best_by_rmse"]
    chosen = client.get("/api/forecast", params={**params, "algorithm": best}, headers=headers)
    assert chosen.status_code == 200
    body = chosen.json()
    # 模型比较选出的算法可直接用于单车预测，预测曲线与比较实验中同一算法的外推一致。
    assert body["model"] == body["algorithm"] == best
    same = next(item for item in comparison["results"] if item["algorithm"] == best)
    assert body["forecast_values"] == same["forecast"]
    assert body["metrics"]["validation_model"] == best
    assert body["metrics"]["test_months"] == comparison["test_months"]
    for key in ("mae", "rmse", "mape", "smape"):
        assert body["metrics"][key] == same[key], key

    naive = client.get(
        "/api/forecast", params={**params, "algorithm": "季节性朴素"}, headers=headers
    )
    assert naive.status_code == 200
    history = naive.json()["history_values"]
    # 季节性朴素按最近 12 个月循环外推，前 6 个月等于去年同期销量。
    assert naive.json()["forecast_values"] == history[-12:][:6]


def test_named_algorithm_rejects_unsuitable_requests(client, register_login):
    _, headers = register_login(admin=True)
    params = {"vehicle": "Model Y", "horizon": 3}
    assert (
        client.get(
            "/api/forecast", params={**params, "algorithm": "不存在"}, headers=headers
        ).status_code
        == 400
    )
    # 在仍在更新的车型中找一个连续历史不足 36 个月的样本，验证算法门槛提示。
    extended = {**headers, "X-NEV-Version": "extended"}
    short = None
    for item in client.get("/api/vehicles", params={"limit": 80}, headers=extended).json()["items"]:
        if item["ambiguous"]:
            continue
        series = client.get(
            "/api/forecast/history", params={"vehicle": item["vehicle"]}, headers=extended
        ).json()
        if not series["stale"] and 8 <= series["history_months"] < 36:
            short = item["vehicle"]
            break
    assert short, "样本中应存在历史不足 36 个月且仍在更新的车型"
    rejected = client.get(
        "/api/forecast",
        params={"vehicle": short, "horizon": 3, "algorithm": "SARIMA"},
        headers=extended,
    )
    assert rejected.status_code == 400 and "至少需要 36 个月" in rejected.json()["detail"]
    _, viewer = register_login()
    assert (
        client.get(
            "/api/forecast", params={**params, "algorithm": "移动平均"}, headers=viewer
        ).status_code
        == 403
    )
