"""经销商库存条件试算。用可手算的输入检查两套情景，不加载市场数据或重跑模型。"""

import pytest
from pydantic import ValidationError

from backend.domain.inventory import calculate_plan
from backend.schemas.inventory import InventoryRequest

LABELS = ["2026-10", "2026-11", "2026-12", "2027-01", "2027-02"]
VALUES = [80, 90, 50, 40, 70]


def _request(**changes):
    data = {
        "expected_digest": "a" * 64,
        "opening_month": "2026-11",
        "opening_stock": 4,
        "target_stock": 3,
        "lead_months": 1,
        "share_percent": 10,
        "months": [
            {"month": "2026-11", "incoming": 1},
            {"month": "2026-12", "incoming": 7, "demand": None},
            {"month": "2027-01", "incoming": 0},
            {"month": "2027-02", "incoming": 8, "demand": 0},
        ],
    }
    return InventoryRequest.model_validate({**data, **changes})


def _plan(request, labels=LABELS, values=VALUES):
    return calculate_plan(
        request,
        labels,
        values,
        run_id=9,
        market_cutoff="2026-11",
        current_month="2026-12",
        version_changed=True,
    )


def test_two_balances_carry_stock_but_never_carry_shortages():
    request = _request()
    before = request.model_dump()
    result = _plan(request)
    assert request.model_dump() == before
    assert result.run_id == 9 and result.version_changed
    assert result.market_cutoff == "2026-11" and result.current_month == "2026-12"
    assert [r.market_sales for r in result.rows] == VALUES[1:]
    assert [r.demand for r in result.rows] == [9, 5, 4, 0]
    assert [r.manual for r in result.rows] == [False, False, False, True]
    assert [r.shortage for r in result.rows] == [4, 0, 2, 0]
    assert [r.opening for r in result.rows] == [4, 0, 3, 3]
    assert [r.additional for r in result.rows] == [0, 1, 4, 0]
    assert [r.order_month for r in result.rows] == [None, "2026-11", "2026-12", None]
    assert [r.unmet for r in result.rows] == [4, 0, 0, 0]
    assert [r.closing for r in result.rows] == [0, 3, 3, 11]
    assert result.total_demand == 18 and result.total_shortage == 6
    assert result.total_additional == 5 and result.total_unmet == 4


@pytest.mark.parametrize(
    ("sales", "share", "expected"),
    [(5000, 0.29, 15), (50_000_000, 0.000001, 1), (49_999_999, 0.000001, 0), (11, 100, 11)],
)
def test_percentage_rounds_half_up_once_per_month(sales, share, expected):
    request = _request(
        share_percent=share, lead_months=0, months=[{"month": "2026-11", "incoming": 0}]
    )
    result = _plan(request, ["2026-11"], [sales])
    row = result.rows[0]
    assert row.demand == expected and not row.manual
    assert row.order_month == ("2026-11" if row.additional else None)
    assert row.unmet == 0


def test_manual_plan_does_not_require_share_or_cap_cumulative_stock():
    limit = 100_000_000
    labels = [f"2027-{month:02}" for month in range(1, 13)]
    request = _request(
        opening_month=labels[0],
        opening_stock=limit,
        target_stock=limit,
        lead_months=12,
        share_percent=None,
        months=[{"month": month, "incoming": limit, "demand": 0} for month in labels],
    )
    result = _plan(request, labels, [limit] * 12)
    assert all(row.manual and row.order_month is None for row in result.rows)
    assert result.rows[-1].closing == 13 * limit
    assert result.total_demand == result.total_additional == 0


def test_lead_time_longer_than_horizon_cannot_eliminate_shortage():
    result = _plan(_request(lead_months=12))
    assert all(not row.additional and row.order_month is None for row in result.rows)
    assert [row.shortage for row in result.rows] == [row.unmet for row in result.rows]
    assert result.total_unmet == result.total_shortage == 6


@pytest.mark.parametrize(
    "invalid",
    [
        {"opening_stock": True},
        {"target_stock": 1.0},
        {"opening_stock": "3"},
        {"target_stock": -1},
        {"opening_stock": 100_000_001},
        {"lead_months": 13},
        {"lead_months": False},
        {"lead_months": -1},
        {"share_percent": None},
        {"share_percent": True},
        {"share_percent": "0.5"},
        {"share_percent": 0},
        {"share_percent": 100.000001},
        {"share_percent": 0.0000001},
        {"share_percent": float("nan")},
        {"expected_digest": "A" * 64},
        {"expected_digest": "0" * 63},
        {"unexpected": 0},
        {"months": []},
        {"months": [{"month": "2026-11"}]},
        {"months": [{"month": "2026-11", "incoming": -1}]},
        {"months": [{"month": "2026-11", "incoming": 0, "demand": False}]},
        {"months": [{"month": "2026-11", "incoming": 0, "market_sales": 0}]},
    ],
)
def test_invalid_request_cannot_be_silently_coerced(invalid):
    with pytest.raises(ValidationError):
        _request(**invalid)


@pytest.mark.parametrize(
    "labels",
    [
        ["2026-12"],
        ["2026-11", "2026-11"],
        ["2026-11", "2026-10"],
        ["2026-11", "2027-01"],
        ["2026-11", "2026-13"],
    ],
)
def test_request_rejects_inconsistent_months(labels):
    with pytest.raises(ValidationError, match="月份"):
        _request(months=[{"month": month, "incoming": 0} for month in labels])


@pytest.mark.parametrize(
    ("labels", "values"),
    [
        (LABELS, VALUES[:-1]),
        (LABELS[:-1], VALUES[:-1]),
        (LABELS[2:], VALUES[2:]),
        (["2026-08", *LABELS[1:]], VALUES),
        (LABELS, [True, *VALUES[1:]]),
        (LABELS, [100_000_001, *VALUES[1:]]),
        (LABELS, [-1, *VALUES[1:]]),
    ],
)
def test_invalid_archive_or_incomplete_selected_window_is_rejected(labels, values):
    with pytest.raises(ValueError, match="月份|归档"):
        _plan(_request(), labels, values)
