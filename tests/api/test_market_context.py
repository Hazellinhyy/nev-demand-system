"""单车实验的输入对齐、身份约束和报价缺失规则。"""

from dataclasses import replace

import pandas as pd
import pytest
from fastapi import HTTPException

from backend.services import market_service as market
from backend.services.market_context import build_context


def _row(month, name="目标", *, maker="甲厂", energy="纯电动", sales=10, price=None, code=""):
    return dict(
        month=pd.Timestamp(month),
        vehicle=name,
        maker=maker,
        energy_type=energy,
        energy_note="",
        sales=sales,
        price_range=price,
        vehicle_id=code,
        rank=1,
    )


def _snapshot(*rows):
    frame = pd.DataFrame(rows)
    return replace(market.BASELINE, sales=frame, cutoff=frame.month.max())


def test_bundled_market_context_uses_only_the_requested_snapshot():
    for snapshot in (market.BASELINE, market.EXTENDED):
        result = build_context("Model Y", "新能源汽车", snapshot)
        frame = market.filtered_sales("新能源汽车", snapshot)
        last = frame.loc[frame.month.eq(snapshot.cutoff)]
        assert result["months"][-1] == snapshot.cutoff.strftime("%Y-%m")
        assert result["maker"] == "特斯拉中国"
        assert result["sales"][-1] + result["other_sales"][-1] == last.sales.sum()
        assert result["competitors"][-1] == last.vehicle.nunique() - 1
        assert result["prices"][:64] == [28.85] * 64
        if snapshot.version_key == "extended":
            assert result["prices"][64:] == [31.625] * 5


def test_context_aligns_latest_contiguous_history_and_excludes_own_sales():
    snap = _snapshot(
        _row("2025-04", sales=40, price="22 - 26"),
        _row("2025-01", sales=100, price="11 - 13"),
        _row("2025-02", "其他", sales=50),
        _row("2025-03", sales=30),
        _row("2025-03", "其他", sales=8),
        _row("2025-03", "其他", maker="乙厂", sales=7),
        _row("2025-03", "混动", energy="插电式混合动力", sales=5),
        _row("2025-04", "燃油车", energy="汽油", sales=99),
    )
    context = build_context(" 目标 ", "新能源汽车", snap)
    assert context == {
        "vehicle": "目标",
        "maker": "甲厂",
        "months": ["2025-03", "2025-04"],
        "sales": [30, 40],
        "other_sales": [20, 0],
        "competitors": [2, 0],
        "prices": [None, 24.0],
    }
    assert build_context("目标", "纯电动", snap)["other_sales"] == [15, 0]
    assert build_context("目标", None, snap)["other_sales"] == [20, 99]


def test_monthly_prices_require_valid_positive_quotes_and_never_backfill():
    quotes = [
        ("26.35 - 36.90", 31.625),
        (" 10万至12万元 ", 11.0),
        ("20.5～21.5", 21.0),
        ("12–16", 14.0),
        ("12—14", 13.0),
        ("15~15", 15.0),
        (12.5, 12.5),
        (0, None),
        ("0.00 - 0.00", None),
        ("0-12", None),
        ("12-0", None),
        ("16-12", None),
        ("-12", None),
        ("12-", None),
        ("12-13-14", None),
        ("优惠2万，售价12万", None),
        ("120000元", None),
        ("暂无报价", None),
        ("", None),
        (pd.NA, None),
        (float("inf"), None),
        (None, None),
        ("9" * 320, None),
    ]
    months = pd.date_range("2024-01", periods=len(quotes), freq="MS")
    snap = _snapshot(*(_row(m, price=p) for m, (p, _) in zip(months, quotes, strict=True)))
    result = build_context("目标", "新能源汽车", snap)
    assert result["prices"] == [expected for _, expected in quotes]
    assert result["other_sales"] == result["competitors"] == [0] * len(quotes)


def test_later_market_observations_do_not_change_earlier_columns():
    rows = [_row("2025-01"), _row("2025-02", price="10-12"), _row("2025-02", "竞品")]
    prefix = build_context("目标", None, _snapshot(*rows))
    extended = _snapshot(
        *rows, _row("2025-03", price="75-90", sales=800), _row("2025-03", "新车", sales=500)
    )
    after = build_context("目标", None, extended)
    for key in ("months", "sales", "other_sales", "competitors", "prices"):
        assert after[key][:-1] == prefix[key]
    with pytest.raises(HTTPException) as error:
        build_context("目标", None, replace(extended, cutoff=pd.Timestamp("2025-02")))
    assert error.value.status_code == 409


def test_context_resolves_names_and_preserves_forecast_rejections():
    alias = _snapshot(_row("2025-01", "星途ES"), _row("2025-01", "其他", sales=7))
    resolved = build_context("星纪元 ES", "新能源汽车", alias)
    assert resolved["vehicle"] == "星途ES"
    assert resolved["other_sales"] == [7]
    with pytest.raises(HTTPException) as error:
        build_context("星途ES", "汽油", alias)
    assert error.value.status_code == 404
    for later in (
        _row("2025-02", "其他"),
        _row("2025-02", maker="乙厂"),
        _row("2025-02", code="2"),
        _row("2025-01"),
    ):
        with pytest.raises(HTTPException) as error:
            build_context("目标", None, _snapshot(_row("2025-01", code="1"), later))
        assert error.value.status_code == 409
