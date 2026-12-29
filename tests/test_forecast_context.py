"""单车多因素试验。用可控序列检查时间边界，用独立的 sklearn 解核对每一步。"""

from __future__ import annotations

import json
import math
from statistics import mean, pstdev

import numpy as np
import pytest
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from backend.domain.forecasting.context import evaluate


def sample(size: int = 70) -> dict:
    # 仅为单元测试构造有变化、可重复的输入，不能用这些数值评价市场预测效果。
    return {
        "months": [f"{2020 + i // 12:04d}-{i % 12 + 1:02d}" for i in range(size)],
        "sales": [10 + 3 * i + i**2 % 29 for i in range(size)],
        "other_sales": [500 + i**2 % 127 for i in range(size)],
        "competitors": [10 + (i * 5) % 7 for i in range(size)],
        "prices": [None if i % 9 == 0 else 20.0 + i % 5 for i in range(size)],
    }


@pytest.mark.parametrize("horizon, minimum", [(1, 26), (3, 32), (6, 41), (12, 59)])
def test_minimum_and_paired_scores(horizon, minimum):
    short = evaluate(**sample(minimum - 1), horizon=horizon)
    assert not short["available"] and str(minimum) in short["reason"]
    assert short["min_months"] == minimum and not short["methods"] and not short["windows"]

    inputs = sample(minimum)
    result = evaluate(**inputs, horizon=horizon)
    assert result["available"] and result["points"] == 2 * horizon
    assert result["price_used"] and result["price_folds"] == result["folds"] == 2
    assert [m["key"] for m in result["methods"]] == [
        "average",
        "seasonal",
        "sales",
        "calendar",
        "market",
        "price",
    ]
    for i, fold in enumerate(result["windows"]):
        stop = minimum - (2 - i) * horizon
        past = inputs["sales"][:stop]
        assert fold["train_end"] == inputs["months"][stop - 1]
        assert fold["months"] == inputs["months"][stop : stop + horizon]
        assert fold["actual"] == inputs["sales"][stop : stop + horizon]
        assert fold["predictions"]["average"] == pytest.approx([mean(past[-3:])] * horizon)
        assert fold["predictions"]["seasonal"] == past[-12:][:horizon]
    for method in result["methods"]:
        pairs = [
            (a, p)
            for w in result["windows"]
            for a, p in zip(w["actual"], w["predictions"][method["key"]], strict=True)
        ]
        errors = [abs(p - a) for a, p in pairs]
        sym = [200 * abs(p - a) / (abs(p) + abs(a) + 1e-9) for a, p in pairs]
        assert method["mae"] == round(mean(errors), 3)
        assert method["rmse"] == round(math.sqrt(mean(e * e for e in errors)), 3)
        assert method["wape"] == round(100 * sum(errors) / sum(a for a, _ in pairs), 3)
        assert method["smape"] == round(mean(sym), 3)
        assert len(method["forecast"]) == horizon
        assert all(type(v) is int and v >= 0 for v in method["forecast"])


def test_future_perturbation_cannot_rewrite_earlier_predictions():
    inputs = sample()
    initial = evaluate(**inputs, horizon=6)
    assert initial == evaluate(**inputs, horizon=6)
    assert initial["folds"] == 5
    for i, window in enumerate(initial["windows"]):
        end = inputs["months"].index(window["train_end"]) + 1
        changed = sample()
        for key in ("sales", "other_sales", "competitors", "prices"):
            changed[key][end:] = [999999] * (len(changed[key]) - end)
        updated = evaluate(**changed, horizon=6)
        assert updated["windows"][:i] == initial["windows"][:i]
        test = updated["windows"][i]
        assert test["actual"] != window["actual"]
        assert test["predictions"] == window["predictions"]
        assert test["price_used"] == window["price_used"]


def test_each_direct_step_matches_independent_training_pipeline():
    inputs = sample()
    horizon = 6
    w = evaluate(**inputs, horizon=horizon)["windows"][-1]
    end = inputs["months"].index(w["train_end"]) + 1
    sales = inputs["sales"][:end]
    quotes = inputs["prices"][:end]
    for step in range(1, horizon + 1):
        origins = range(11, end - step)
        quote_mean = mean(quotes[t] for t in origins if quotes[t] is not None)

        def features(t):
            # 样本从 1 月起，目标月份可由起点直接推算，不需要未来销量或报价。
            angle = (t + step) % 12 * math.pi / 6
            return [
                sales[t],
                mean(sales[t - 2 : t + 1]),
                mean(sales[t - 11 : t + 1]),
                pstdev(sales[t - 5 : t + 1]),
                math.sin(angle),
                math.cos(angle),
                inputs["other_sales"][t],
                inputs["competitors"][t],
                0 if quotes[t] is None else quotes[t] - quote_mean,
                int(quotes[t] is None),
            ]

        for key, width in (("sales", 4), ("calendar", 6), ("market", 8), ("price", 10)):
            model = make_pipeline(StandardScaler(), Ridge(alpha=10.0, solver="svd"))
            model.fit([features(t)[:width] for t in origins], [sales[t + step] for t in origins])
            expected = max(0.0, float(model.predict([features(end - 1)[:width]])[0]))
            assert w["predictions"][key][step - 1] == pytest.approx(expected, abs=1e-8)


def test_missing_prices_do_not_create_variation_or_invalid_json():
    inputs = sample(60)
    inputs["prices"] = [20.0, None, np.nan, 0.0, -2.0, np.inf] * 10
    result = evaluate(**inputs, horizon=3)
    assert result["price_count"] == 10 and not result["price_used"]
    assert "没有变化" in result["price_reason"] and not result["price_folds"]
    assert "price" not in {m["key"] for m in result["methods"]}
    assert all(f["predictions"]["price"] == f["predictions"]["market"] for f in result["windows"])
    json.dumps(result, allow_nan=False)
    inputs["prices"] = [None] * 60
    missing = evaluate(**inputs, horizon=3)
    assert "不足" in missing["price_reason"] and missing["price_count"] == 0
    assert result["methods"] == missing["methods"]


def test_source_switch_only_is_not_a_price_signal():
    inputs = sample(84)
    split = inputs["months"].index("2026-06")
    inputs["prices"] = [25.0] * split + [21.0] * (84 - split)
    inputs["prices"][35] = None
    result = evaluate(**inputs, horizon=3, price_break="2026-06")
    assert not result["price_used"] and not result["price_folds"]
    assert "来源" in result["price_reason"]
    assert not any(row["key"] == "price" for row in result["methods"])
    assert evaluate(**inputs, horizon=3)["price_used"]


def test_late_variation_does_not_enable_earlier_price_models():
    inputs = sample(60)
    inputs["prices"] = [30.0] * 60
    original = evaluate(**inputs, horizon=3)
    inputs["prices"][52] = 28.0
    changed = evaluate(**inputs, horizon=3)
    assert not original["price_used"] and changed["price_used"]
    assert changed["price_folds"] == 1
    assert changed["windows"][:-1] == original["windows"][:-1]
    assert changed["methods"][:-1] == original["methods"]


def test_quotes_centered_within_each_source_and_new_source_treated_as_missing():
    inputs = sample(60)
    split = inputs["months"][54]
    before = evaluate(**inputs, horizon=3, price_break=split)
    inputs["prices"][54:] = [v + 100 if v is not None else None for v in inputs["prices"][54:]]
    after = evaluate(**inputs, horizon=3, price_break=split)
    assert before["price_used"] and after["price_used"]
    for a, b in zip(before["windows"], after["windows"], strict=True):
        assert a["predictions"]["price"] == pytest.approx(b["predictions"]["price"])
    assert before["methods"] == after["methods"]
    last = inputs["months"][-1]
    new_source = evaluate(**inputs, horizon=3, price_break=last)
    inputs["prices"][-1] = None
    unknown = evaluate(**inputs, horizon=3, price_break=last)
    assert new_source["methods"] == unknown["methods"]


def test_constant_zero_series_and_zero_denominator():
    inputs = sample(36)
    for key in ("sales", "other_sales", "competitors"):
        inputs[key] = [0] * 36
    result = evaluate(**inputs, horizon=3)
    for method in result["methods"]:
        assert method["wape"] is None and method["smape"] == 0
        assert method["mae"] == method["rmse"] == 0
        assert method["forecast"] == [0, 0, 0]


@pytest.mark.parametrize("horizon", [True, 2, 13, 3.0])
def test_invalid_period(horizon):
    with pytest.raises(ValueError, match="周期"):
        evaluate(**sample(), horizon=horizon)


def test_invalid_or_misaligned_observations_rejected():
    inputs = sample(40)
    inputs["months"][20] = inputs["months"][19]
    with pytest.raises(ValueError, match="连续"):
        evaluate(**inputs, horizon=3)
    with pytest.raises(ValueError, match="YYYY-MM"):
        evaluate(**sample(), horizon=3, price_break="2020-13")
    inputs = sample()
    inputs["prices"] = []
    with pytest.raises(ValueError, match="对应"):
        evaluate(**inputs, horizon=3)
    for key in ("sales", "other_sales", "competitors"):
        inputs = sample()
        inputs[key][0] = -1
        with pytest.raises(ValueError, match="非负整数"):
            evaluate(**inputs, horizon=3)
