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

    _, admin = register_login()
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
    assert (
        client.post("/api/forecast-runs", json=payload, headers=admin).status_code
        == 200
    )
    comp["forecast_labels"] = ["2023-11"]
    assert (
        client.post("/api/forecast-runs", json=payload, headers=admin).status_code
        == 409
    )
    x = client.get("/api/experiment/export.xlsx", params=opt, headers=admin)
    book = openpyxl.load_workbook(io.BytesIO(x.content))
    assert (
        "回测明细" in book.sheetnames
        and "预测月份" not in book.sheetnames
        and "样本外推" not in book.sheetnames
    )
    assert book["实验条件"]["B2"].value == "历史回测"
    text = client.get(
        "/api/experiment/report.md", params=opt, headers=admin
    ).content.decode("utf-8-sig")
    assert (
        "无外推区间" in text
        and "2023-10" in text
        and "## 未来预测" not in text
        and "## 样本外推" not in text
    )
    assert book["销量与能源依据"].max_row == 32


def test_forecast_uses_replaced_estimator(monkeypatch, client, register_login):
    _, headers = register_login()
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
