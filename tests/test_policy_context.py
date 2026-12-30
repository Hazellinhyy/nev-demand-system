"""在独立预测起点核对公告可见性、有效区间及修订。全程读取本地档案。"""

# cspell:words ndrc mofcom
import json
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from backend.domain.forecasting.policy import policy_features

EVENTS = json.loads(
    (Path(__file__).resolve().parents[1] / "data/industry/policy.json").read_text(encoding="utf-8")
)


def test_official_sources_and_event_dates():
    for row in EVENTS:
        assert row["kind"] in ("tax", "scrap")
        assert row["title"] and row["code"] and row["scope"]
        assert date.fromisoformat(row["issued"]) <= date.fromisoformat(row["published"])
        assert date.fromisoformat(row["start"]) <= date.fromisoformat(row["end"])
        assert (row["rate"] is None and row["kind"] == "scrap") or 0 < row["rate"] <= 1
        assert (row["cap_yuan"] is None and row["kind"] == "tax") or row["cap_yuan"] > 0
        for key in ("url", "attachment"):
            if key in row:
                url = urlsplit(row[key])
                assert url.scheme == "https" and url.netloc in {
                    "szs.mof.gov.cn",
                    "www.ndrc.gov.cn",
                    "www.mofcom.gov.cn",
                }


@pytest.mark.parametrize(
    "published, target, rate, cap",
    [
        ("2014-08", "2015-01", 1.0, None),
        ("2017-12", "2018-01", 1.0, None),
        ("2020-04", "2021-01", 1.0, None),
        ("2022-09", "2023-01", 1.0, None),
        ("2023-06", "2024-01", 1.0, 30000),
        ("2023-06", "2026-01", 0.5, 15000),
    ],
)
def test_tax_uses_publication_month(published, target, rate, cap):
    previous = f"{published[:4]}-{int(published[-2:]) - 1:02d}"
    unknown = policy_features(EVENTS, previous, target)
    assert unknown["tax_relief_rate"] is unknown["tax_cap_yuan"] is None
    assert unknown["tax_cut_next_month"] is None
    known = policy_features(EVENTS, published, target)
    assert known["tax_relief_rate"] == rate
    assert known["tax_cap_yuan"] == cap


def test_tax_cut_requires_both_months_known_at_the_same_origin():
    assert policy_features(EVENTS, "2022-08", "2022-12")["tax_cut_next_month"] is None
    assert policy_features(EVENTS, "2022-09", "2022-12")["tax_cut_next_month"] == 0
    assert policy_features(EVENTS, "2023-05", "2023-12")["tax_cut_next_month"] is None
    assert policy_features(EVENTS, "2023-06", "2023-12")["tax_cut_next_month"] == 1
    assert policy_features(EVENTS, "2024-12", "2025-11")["tax_cut_next_month"] == 0
    assert policy_features(EVENTS, "2024-12", "2025-12")["tax_cut_next_month"] == 1
    assert policy_features(EVENTS, "2026-10", "2027-12")["tax_cut_next_month"] is None


def test_retroactive_raise_does_not_rewrite_early_forecasts():
    assert policy_features(EVENTS, "2024-03", "2024-05")["scrap_cap_yuan"] is None
    assert policy_features(EVENTS, "2024-04", "2024-05")["scrap_cap_yuan"] == 10000
    for events in (EVENTS, EVENTS[::-1]):
        assert policy_features(events, "2024-06", "2024-08")["scrap_cap_yuan"] == 10000
        assert policy_features(events, "2024-07", "2024-08")["scrap_cap_yuan"] == 20000
    # 模拟签发后晚一个月才发布，检查判断依据为公开时间。
    delayed = [
        event | {"published": "2024-08-01"} if event["published"] == "2024-07-25" else event
        for event in EVENTS
    ]
    assert policy_features(delayed, "2024-07", "2024-08")["scrap_cap_yuan"] == 10000


def test_annual_rounds_are_independent_of_tax_and_previous_subsidy():
    assert policy_features(EVENTS, "2024-12", "2025-01")["scrap_cap_yuan"] is None
    fixed = policy_features(EVENTS, "2025-01", "2025-02")
    assert fixed["scrap_cap_yuan"] == 20000 and fixed["scrap_price_rate"] is None
    for year in (2025, 2026):
        target = f"{year + 1}-01"
        early = policy_features(EVENTS, f"{year}-11", target)
        assert early["tax_relief_rate"] == 0.5
        assert early["scrap_cap_yuan"] is early["scrap_price_rate"] is None
        known = policy_features(EVENTS, f"{year}-12", target)
        assert known["scrap_cap_yuan"] == 20000 and known["scrap_price_rate"] == 0.12
    assert set(policy_features(EVENTS, "2026-12", "2028-01").values()) == {None}


@pytest.mark.parametrize(
    "step, tax, next_month, impending, scrap",
    [(1, 141, 140, 2, 29), (3, 137, 136, 2, 23), (6, 129, 127, 2, 14), (12, 103, 99, 1, 0)],
)
def test_calendar_coverage_and_variation(step, tax, next_month, impending, scrap):
    months = [f"{2015 + i // 12}-{1 + i % 12:02d}" for i in range(142)]
    rows = [policy_features(EVENTS, a, b) for a, b in zip(months, months[step:])]
    assert sum(row["tax_relief_rate"] is not None for row in rows) == tax
    assert sum(row["tax_cut_next_month"] is not None for row in rows) == next_month
    assert sum(row["tax_cut_next_month"] == 1 for row in rows) == impending
    assert sum(row["scrap_cap_yuan"] is not None for row in rows) == scrap
    rates = {row["scrap_price_rate"] for row in rows} - {None}
    assert rates == ({0.12} if scrap else set())


def test_invalid_inputs_and_conflicting_rules_are_rejected():
    with pytest.raises(ValueError, match="YYYY-MM"):
        policy_features(EVENTS, "2025-13", "2026-02")
    with pytest.raises(ValueError, match="早于"):
        policy_features(EVENTS, "2024-07", "2024-05")
    with pytest.raises(ValueError, match="多条"):
        policy_features(EVENTS + [EVENTS[0] | {"rate": 0.5}], "2015-01", "2015-02")
