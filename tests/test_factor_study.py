"""仅用人工序列核对起点、特征和评分算法。这些月份和数值不代表市场实绩。"""

import math
from statistics import mean, pstdev

import pytest
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from backend.domain.forecasting.context import evaluate
from backend.domain.forecasting.factor_study import FactorBook, Signal, evaluate_factors

SIGNALS = ("charging", "price", "attention")
SIZE = 60


def month(i: int) -> str:
    return f"{2020 + i // 12}-{i % 12 + 1:02d}"


def signal(i: int, lag: int = 1) -> Signal:
    return Signal(
        month=month(i),
        available=month(i + lag) + "-15",
        value=float((i * 13) % 17 - 4),
        url="https://example.org/test",
    )


def series() -> dict[str, list[Signal]]:
    return {
        "charging": [signal(i) for i in range(SIZE)],
        "price": [signal(i) for i in range(21, SIZE)],
        "attention": [signal(i, lag=2) for i in range(15, SIZE) if i not in (22, 25)],
    }


# 人工构造两个在首折前就已公布、已发生切换的税额档位，使四组联合检验可用。
EVENTS = [
    dict(kind="tax", published="2020-01-01", start=start, end=end, rate=rate, cap_yuan=None)
    for start, end, rate in (("2020-01-01", "2021-12-31", 1.0), ("2022-01-01", "2026-12-31", 0.5))
]


def study(step=3, changed_after=SIZE, size=SIZE) -> dict:
    samples = {
        "months": [month(i) for i in range(size)],
        "sales": [200 + 3 * i + i * i % 29 for i in range(size)],
        "other_sales": [3000 + i * 7 % 57 for i in range(size)],
        "competitors": [5 + i % 7 for i in range(size)],
        "prices": [None] * size,
    }
    for key in ("sales", "other_sales", "competitors"):
        samples[key][changed_after + 1 :] = [9000] * max(0, size - changed_after - 1)
    return {
        **evaluate(**samples, horizon=step),
        "inputs": samples,
        "as_of": month(size - 1),
        "forecast_labels": [month(size + i) for i in range(step)],
    }


def results(data, signals, events=EVENTS):
    rows = evaluate_factors(data, FactorBook(events, signals))
    return {r["key"]: r for r in rows}


def test_measurements_respect_publication_and_expire_after_two_calendar_months():
    older, slower, newer = signal(10), signal(11, 2), signal(12)
    book = FactorBook([], {"price": [newer, older, slower]})
    assert book.measures("2020-11")["price"] is None
    assert book.measures("2020-12")["price"] == older
    assert book.measures("2021-01")["price"] == older
    assert book.measures("2021-02")["price"] == newer
    assert book.measures("2021-04")["price"] is None


def test_future_inputs_and_late_revisions_cannot_rewrite_an_earlier_fold():
    initial = results(study(), series())
    changed_at = 2
    origin = initial["charging"]["windows"][changed_at]["origin"]
    inputs = series()
    for rows in inputs.values():
        for row in rows:
            # 包括统计期在起点以前、但尚未公开的月报。
            if row["available"][:7] > origin:
                row["value"] += 10000
    revision = EVENTS[1] | {"published": "2024-04-01", "rate": 0.75}
    assert origin == "2024-03"
    revised = results(study(changed_after=50), inputs, [*EVENTS, revision])
    for key, original in initial.items():
        before = original["windows"]
        after = revised[key]["windows"]
        assert before[:changed_at] == after[:changed_at]
        a, b = before[changed_at], after[changed_at]
        assert a["actual"] != b["actual"]
        assert a["prediction"] and a["prediction"] == b["prediction"]
        assert a["features"] == b["features"]
        assert before[-1]["features"] != after[-1]["features"]


def test_lagged_attention_matches_independent_ridge_with_training_only_imputation():
    data = study()
    rows = data["inputs"]
    sales = rows["sales"]
    # 统计月 i 在 i+2 月才可用，缺失时更早的记录均已过期。
    observed = {i + 2: float(i * 13 % 17 - 4) for i in range(15, SIZE) if i not in (22, 25)}
    result = results(data, series())["attention"]
    for window in [*result["windows"], result["current"]]:
        last = rows["months"].index(window["origin"])
        assert window["features"] == [{"attention": observed[last]}] * 3
        for step in (1, 2, 3):
            train = range(11, last - step + 1)
            fill = mean(observed[i] for i in train if i in observed)

            def features(i):
                angle = (i + step) % 12 * math.pi / 6
                return [
                    sales[i],
                    mean(sales[i - 2 : i + 1]),
                    mean(sales[i - 11 : i + 1]),
                    pstdev(sales[i - 5 : i + 1]),
                    math.sin(angle),
                    math.cos(angle),
                    rows["other_sales"][i],
                    rows["competitors"][i],
                    observed.get(i, fill),
                ]

            model = make_pipeline(StandardScaler(), Ridge(alpha=10, solver="svd"))
            model.fit([features(i) for i in train], [sales[i + step] for i in train])
            expected = max(0, float(model.predict([features(last)])[0]))
            assert window["prediction"][step - 1] == pytest.approx(expected, abs=1e-8)


@pytest.mark.parametrize("key", SIGNALS)
@pytest.mark.parametrize("case", ["omitted", "empty", "constant"])
def test_missing_or_constant_signal_disables_itself_and_joint_model_only(key, case):
    inputs = series()
    if case == "omitted":
        del inputs[key]
    elif case == "empty":
        inputs[key] = []
    else:
        for row in inputs[key]:
            row["value"] = 0.5
    output = results(study(), inputs)
    for method in (key, "combined"):
        result = output[method]
        assert result["folds"] == result["points"] == 0 and result["score"] is None
        for row in [*result["windows"], result["current"]]:
            assert row["reason"] and row["prediction"] == row["features"] == []
    assert all(output[name]["folds"] == 5 for name in SIGNALS if name != key)


def test_stale_current_signal_cannot_be_imputed_from_usable_training_history():
    inputs = series()
    inputs["charging"] = inputs["charging"][:57]
    output = results(study(), inputs)
    for method in ("charging", "combined"):
        assert output[method]["folds"] == 5
        assert output[method]["score"] is not None
        current = output[method]["current"]
        assert current["origin"] == month(59) and current["reason"]
        assert not current["prediction"] and not current["features"]


def test_reusing_five_releases_across_ten_training_months_does_not_meet_minimum():
    inputs = series()
    inputs["price"] = [signal(i) for i in (32, 34, 36, 38, 40, 43)]
    first = results(study(), inputs)["price"]["windows"][0]
    assert first["origin"] == month(44) and not first["prediction"]
    assert "不足" in first["reason"]


@pytest.mark.parametrize("start, folds", [(37, 4), (46, 1)])
def test_entire_fold_skipped_if_later_step_unavailable_and_scores_use_paired_windows(start, folds):
    inputs = series()
    inputs["price"] = [signal(i) for i in range(start, SIZE)]
    # 起点为第 45 个月。取上一月已公开价格，一步能用六期训练，三步只能用四期。
    if start == 37:
        one = study(1, size=45)
        assert results(one, inputs)["price"]["current"]["prediction"]
    output = results(study(), inputs)
    for method in ("price", "combined"):
        result = output[method]
        first = result["windows"][0]
        assert first["reason"] and first["features"] == first["prediction"] == []
        valid = [w for w in result["windows"] if w["prediction"]]
        assert len(valid) == result["folds"] == folds
        assert result["points"] == 3 * folds
        assert all(len(w["prediction"]) == 3 for w in valid)
        if folds < 2:
            assert result["score"] is None
            continue
        for field, metric in (
            ("prediction", "augmented"),
            ("baseline", "baseline"),
            ("average", "average"),
        ):
            errors = [abs(p - y) for w in valid for p, y in zip(w[field], w["actual"], strict=True)]
            total = sum(sum(w["actual"]) for w in valid)
            assert result["score"][metric] == {
                "mae": round(mean(errors), 3),
                "rmse": round(math.sqrt(mean(e**2 for e in errors)), 3),
                "wape": round(100 * sum(errors) / total, 3),
            }


def test_bulk_scores_weight_sales_and_drop_unpaired_origins():
    from scripts.audit.factor_study import common_sample, summarize

    def window(origin, actual, prediction):
        return dict(
            origin=origin,
            actual=[actual],
            prediction=[prediction],
            average=[12],
            baseline=[14],
        )

    first = window("2024-01", 5, 8)
    second = window("2024-02", 95, 98)
    third = window("2024-03", 1, 100)
    score = {"mae_saved": 42}
    groups = [
        dict(key="price", windows=[first, second, third], common_score=score),
        dict(key="combined", windows=[first, second, third | {"prediction": []}]),
    ]
    report = common_sample([("A", groups)], "price")
    assert report["vehicles"] == 1 and report["points"] == 2
    assert report["actual"] == 100 and report["wins"] == 1
    assert report["scores"]["prediction"] == {"mae": 3.0, "rmse": 3.0, "wape": 6.0}
    assert set(report["by_origin"]) == {"2024-01", "2024-02"}
    assert report["by_origin"]["2024-01"]["scores"]["prediction"]["wape"] == 60
    excluded = summarize([("B", dict(score=None, windows=[third]))])
    assert not excluded["scores"] and excluded["vehicles"] == 0
