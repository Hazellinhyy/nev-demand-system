"""同一份发布视图下复用统计，不跨发布、不跨筛选、不泄露可变结果。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from backend.domain.market_metrics import VEHICLE_KEYS
from backend.services import market_analysis as analysis
from backend.services import market_service as market

NEV = "新能源汽车"


def test_one_aggregation_for_overview_paging_and_export(monkeypatch):
    snap = market._snapshot(market.BASELINE.sales.copy(), "baseline")
    monkeypatch.setattr(market, "BASELINE", snap)
    with patch.object(analysis, "scoped_rows", wraps=analysis.scoped_rows) as scan:
        original = analysis.overview(energy_type=NEV)
        result = analysis.ranking("vehicle", energy_type=NEV)
        assert result["items"] == original["top_vehicles"]
        other = analysis.ranking("maker", page=2, order="asc", energy_type=NEV)
        assert other["page"] == 2
        _, rows = analysis.export_table("vehicle", q="model y", energy_type=NEV)
        assert any(row["车型"] == "Model Y" for row in rows)
        assert scan.call_count == 1
        original["top_vehicles"][0]["sales"] = -1
        original["meta"]["makers"].clear()
        result["items"][0]["sales"] = -2
        after = analysis.overview(energy_type=NEV)
        assert after["top_vehicles"][0]["sales"] > 0 and after["meta"]["makers"]
        assert analysis.ranking("vehicle", energy_type=NEV)["items"] == after["top_vehicles"]
        filtered = analysis.overview(maker="比亚迪", energy_type=NEV)
        assert filtered["kpis"]["maker_count"] == 1 and scan.call_count == 2


def test_concurrent_reads_do_not_recompute_or_hide_same_month_revision(monkeypatch):
    sales = market.BASELINE.sales.copy()
    monkeypatch.setattr(market, "BASELINE", market._snapshot(sales, "baseline"))
    gate = Barrier(6, timeout=12)

    def query(_):
        gate.wait()
        return analysis.overview(energy_type=NEV)

    with patch.object(analysis, "scoped_rows", wraps=analysis.scoped_rows) as scan:
        with ThreadPoolExecutor(max_workers=6) as pool:
            values = list(pool.map(query, range(6)))
        assert all(value == values[0] for value in values)
        assert scan.call_count == 1
        updated = sales.copy()
        first = updated.index[updated.vehicle.eq("Model Y")][0]
        updated["sales"] = updated.sales + (updated.index == first)
        monkeypatch.setattr(market, "BASELINE", market._snapshot(updated, "baseline"))
        revised = analysis.overview(energy_type=NEV)
        assert revised["kpis"]["total_sales"] == values[0]["kpis"]["total_sales"] + 1
        assert revised["meta"]["version_digest"] != values[0]["meta"]["version_digest"]
        assert scan.call_count == 2


def test_sparse_comparisons_follow_calendar_and_retain_last_observation():
    # 用真实销量倒序输入，逐一核对跨年、同比、停销与同名车型。对照值直接取相应自然月。
    snapshot = market.BASELINE
    frame = market.scoped_rows(snapshot=snapshot, identify=True, energy_type=NEV).iloc[::-1]
    reference = frame.month.max()
    months = frame.month.dt.year * 12 + frame.month.dt.month
    end = reference.year * 12 + reference.month
    monthly = frame.groupby([*VEHICLE_KEYS, months]).sales.sum()
    records = analysis._rank(frame, "vehicle")
    assert sum(row["sales"] for row in records) == int(frame.sales.sum())
    assert any(row["last_observation"] < row["latest_month"] for row in records)
    for row in records:
        identity = row["name"], row["maker"], row["energy_type"], row["vehicle_id"] or ""
        current = monthly.get((*identity, end))
        assert row["latest_sales"] == current
        for field, offset in (("mom", 1), ("yoy", 12)):
            prior = monthly.get((*identity, end - offset))
            if current is None or not prior:
                assert row[field] is None
            else:
                assert row[field] == round(100 * int(current - prior) / int(prior), 2)
        year, month = map(int, row["last_observation"].split("-"))
        assert row["last_observed_sales"] == monthly[(*identity, year * 12 + month)]
