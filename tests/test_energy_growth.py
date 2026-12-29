"""动力分解的比较月份、分母和缺测边界。"""

import json

import pandas as pd
import pytest

from backend.domain.energy_growth import energy_growth, matched_growth


def samples(*rows: tuple[str, str, int]) -> pd.DataFrame:
    data = pd.DataFrame(rows, columns=pd.Index(["month", "energy_type", "sales"]))
    data["month"] = pd.to_datetime(data.month, format="%Y-%m")
    data["vehicle"] = [f"车型{i}" for i in range(len(data))]
    return data


def test_yoy_aggregates_rows_keeps_mixed_power_and_reconciles_contributions():
    frame = samples(
        ("2025-10", "纯电动", 30),
        ("2025-10", "插电式混合动力", 40),
        ("2025-10", "新能源（多种动力）", 10),
        ("2026-09", "纯电动", 999),
        ("2026-10", "纯电动", 45),
        ("2026-10", "新能源（多种动力）", 10),
        ("2026-10", "插电式混合动力", 30),
        ("2026-10", "纯电动", 15),
        ("2026-11", "未匹配", 999),
    )
    before = frame.copy()
    result = energy_growth(frame, "2026-10", "yoy")
    pd.testing.assert_frame_equal(frame, before)
    json.dumps(result, allow_nan=False)
    assert {k: v for k, v in result.items() if k != "items"} == {
        "month": "2026-10",
        "base_month": "2025-10",
        "comparison": "yoy",
        "sales": 100,
        "base_sales": 80,
        "delta": 20,
        "growth_pct": 25,
    }
    rows = result["items"]
    assert [r["energy_type"] for r in rows] == ["纯电动", "插电式混合动力", "新能源（多种动力）"]
    assert rows[0] == {
        "energy_type": "纯电动",
        "sales": 60,
        "base_sales": 30,
        "delta": 30,
        "growth_pct": 100,
        "share_pct": 60,
        "base_share_pct": 37.5,
        "share_change_pp": 22.5,
        "contribution_pp": 37.5,
    }
    assert [r["growth_pct"] for r in rows] == [100, -25, 0]
    assert [r["contribution_pp"] for r in rows] == [37.5, -12.5, 0]
    assert sum(r["contribution_pp"] for r in rows) == result["growth_pct"]
    assert sum(r["share_change_pp"] for r in rows) == 0


def test_mom_crosses_year_and_rounds_only_after_subtracting_shares():
    frame = samples(
        ("2025-01", "纯电动", 900),
        ("2025-12", "纯电动", 1),
        ("2025-12", "增程式", 2),
        ("2026-01", "纯电动", 2),
        ("2026-01", "增程式", 5),
    )
    result = energy_growth(frame, "2026-01", "mom")
    assert result["base_month"] == "2025-12"
    assert result["comparison"] == "mom" and result["growth_pct"] == 133.333333
    electric = result["items"][1]
    assert electric["share_pct"] == 28.571429
    assert electric["base_share_pct"] == 33.333333
    assert electric["share_change_pp"] == -4.761905
    assert electric["contribution_pp"] == 33.333333


def test_missing_month_never_uses_neighbor_or_zero():
    frame = samples(("2026-06", "增程式", 8), ("2026-08", "纯电动", 10))
    missing_base = energy_growth(frame, "2026-08", "mom")
    assert missing_base["base_month"] == "2026-07"
    assert missing_base["sales"] == 10 and missing_base["base_sales"] is None
    assert missing_base["items"][0]["share_pct"] == 100
    missing_current = energy_growth(frame, "2026-07", "mom")
    assert missing_current["sales"] is None and missing_current["base_sales"] == 8
    assert missing_current["items"][0]["base_share_pct"] == 100
    for result in (missing_base, missing_current):
        assert result["growth_pct"] is None and result["delta"] is None
        assert len(result["items"]) == 1
        for key in ("delta", "growth_pct", "share_change_pp", "contribution_pp"):
            assert result["items"][0][key] is None
    empty = energy_growth(frame.iloc[:0], "2026-08", "yoy")
    assert not empty["items"] and empty["sales"] is None and empty["base_sales"] is None


def test_category_only_in_one_month_has_no_imputed_change():
    frame = samples(
        ("2026-06", "纯电动", 7),
        ("2026-06", "未匹配", 3),
        ("2026-07", "纯电动", 8),
        ("2026-07", "多种能源/待核验", 2),
    )
    frame["energy_type"] = frame.energy_type.astype("category")
    result = energy_growth(frame, "2026-07", "mom")
    assert result["delta"] == 0 and result["growth_pct"] == 0
    common, new, absent = result["items"]
    assert common["contribution_pp"] == 10
    assert (new["energy_type"], new["sales"], new["base_sales"]) == ("多种能源/待核验", 2, None)
    assert (absent["energy_type"], absent["sales"], absent["base_sales"]) == ("未匹配", None, 3)
    assert new["base_share_pct"] is None and absent["share_pct"] is None
    for row in (new, absent):
        for key in ("growth_pct", "delta", "contribution_pp", "share_change_pp"):
            assert row[key] is None


def test_zero_category_and_zero_sample_have_distinct_denominators():
    frame = samples(
        ("2026-01", "纯电动", 0),
        ("2026-01", "增程式", 10),
        ("2026-02", "纯电动", 4),
        ("2026-02", "增程式", 0),
    )
    electric, extended = energy_growth(frame, "2026-02", "mom")["items"]
    assert electric["growth_pct"] is None and electric["base_share_pct"] == 0
    assert electric["share_change_pp"] == 100 and electric["contribution_pp"] == 40
    assert extended["growth_pct"] == -100 and extended["share_pct"] == 0
    result = energy_growth(frame.loc[frame.energy_type == "纯电动"], "2026-02", "mom")
    assert result["base_sales"] == 0 and result["delta"] == 4
    assert result["growth_pct"] is None
    row = result["items"][0]
    assert row["share_pct"] == 100 and row["delta"] == 4
    for key in ("base_share_pct", "growth_pct", "contribution_pp", "share_change_pp"):
        assert row[key] is None
    zero = energy_growth(frame.loc[frame.energy_type == "增程式"], "2026-02", "mom")["items"][0]
    assert zero["share_pct"] is None and zero["share_change_pp"] is None
    assert zero["growth_pct"] == zero["contribution_pp"] == -100


@pytest.mark.parametrize("month", ["2026-1", "2026-13", "2026-01-01"])
def test_requires_calendar_month(month):
    with pytest.raises(ValueError, match="YYYY-MM"):
        energy_growth(pd.DataFrame(), month, "mom")


def test_matched_growth_excludes_ambiguous_duplicate_new_and_changed_series():
    frame = pd.DataFrame(
        [
            ("2025-10", "甲", "厂商一", "纯电动", 10),
            ("2026-10", "甲", "厂商一", "纯电动", 14),
            ("2025-10", "乙", "厂商一", "增程式", 5),
            ("2026-10", "乙", "厂商一", "增程式", 4),
            ("2025-10", "换动力", "厂商一", "纯电动", 50),
            ("2026-10", "换动力", "厂商一", "新能源（多种动力）", 70),
            ("2025-10", "有歧义", "厂商一", "插电式混合动力", 20),
            ("2026-10", "有歧义", "厂商一", "插电式混合动力", 30),
            ("2025-10", "换厂商", "厂商一", "增程式", 80),
            ("2026-10", "换厂商", "厂商二", "纯电动", 90),
            ("2025-10", "重复", "厂商一", "纯电动", 6),
            ("2026-10", "重复", "厂商一", "纯电动", 6),
            ("2026-10", "重复", "厂商一", "纯电动", 8),
            ("2026-10", "新进入", "厂商一", "纯电动", 100),
            ("2025-10", "退出", "厂商一", "纯电动", 40),
            ("2026-09", "甲", "厂商一", "增程式", 500),
        ],
        columns=pd.Index(["month", "vehicle", "maker", "energy_type", "sales"]),
    )
    frame["month"] = pd.to_datetime(frame.month, format="%Y-%m")
    frame["ambiguous"] = frame.vehicle.eq("有歧义")
    frame["code"] = ""
    original = frame.copy()
    result = energy_growth(frame, "2026-10", "yoy")
    matched = matched_growth(frame, result)
    pd.testing.assert_frame_equal(frame, original)
    assert matched is not None
    assert matched == {
        "count": 2,
        "changed_count": 1,
        "breakdown": energy_growth(frame.iloc[:4], "2026-10", "yoy"),
    }
    assert matched["breakdown"]["growth_pct"] == 20


def test_matched_growth_distinguishes_empty_pairs_from_missing_periods():
    frame = samples(
        ("2025-12", "纯电动", 0),
        ("2026-01", "新能源（多种动力）", 15),
        ("2026-01", "增程式", 20),
    )
    frame = frame.assign(vehicle=["甲", "甲", "乙"], maker="厂商", ambiguous=False, code="")
    result = energy_growth(frame, "2026-01", "mom")
    assert matched_growth(frame, result) == {
        "count": 0,
        "changed_count": 1,
        "breakdown": energy_growth(frame.iloc[:0], "2026-01", "mom"),
    }
    for part in (frame.iloc[:1], frame.iloc[1:], frame.iloc[:0]):
        assert matched_growth(part, energy_growth(part, "2026-01", "mom")) is None
    frame.loc[1, "energy_type"] = "纯电动"
    matched = matched_growth(frame, energy_growth(frame, "2026-01", "mom"))
    assert matched is not None and matched["count"] == 1 and matched["changed_count"] == 0
    assert matched["breakdown"]["base_sales"] == 0
    assert matched["breakdown"]["growth_pct"] is None
