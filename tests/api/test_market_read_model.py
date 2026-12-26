"""同一份发布视图下复用统计，不跨发布、不跨筛选、不泄露可变结果。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from backend.services import market_analysis as analysis
from backend.services import market_service as market

NEV = {"energy_type": "新能源汽车"}


def test_one_aggregation_for_overview_paging_and_export(monkeypatch):
    snap = market._snapshot(market.BASELINE.sales.copy(), "baseline")
    monkeypatch.setattr(market, "BASELINE", snap)
    with patch.object(analysis, "scoped_rows", wraps=analysis.scoped_rows) as scan:
        original = analysis.overview(**NEV)
        result = analysis.ranking("vehicle", **NEV)
        assert result["items"] == original["top_vehicles"]
        other = analysis.ranking("maker", page=2, order="asc", **NEV)
        assert other["page"] == 2
        _, rows = analysis.export_table("vehicle", q="model y", **NEV)
        assert any(row["车型"] == "Model Y" for row in rows)
        assert scan.call_count == 1
        original["top_vehicles"][0]["sales"] = -1
        original["meta"]["makers"].clear()
        result["items"][0]["sales"] = -2
        after = analysis.overview(**NEV)
        assert after["top_vehicles"][0]["sales"] > 0 and after["meta"]["makers"]
        assert analysis.ranking("vehicle", **NEV)["items"] == after["top_vehicles"]
        filtered = analysis.overview(maker="比亚迪", **NEV)
        assert filtered["kpis"]["maker_count"] == 1 and scan.call_count == 2


def test_concurrent_reads_do_not_recompute_or_hide_same_month_revision(monkeypatch):
    sales = market.BASELINE.sales.copy()
    monkeypatch.setattr(market, "BASELINE", market._snapshot(sales, "baseline"))
    gate = Barrier(6, timeout=12)

    def query(_):
        gate.wait()
        return analysis.overview(**NEV)

    with patch.object(analysis, "scoped_rows", wraps=analysis.scoped_rows) as scan:
        with ThreadPoolExecutor(max_workers=6) as pool:
            values = list(pool.map(query, range(6)))
        assert all(value == values[0] for value in values)
        assert scan.call_count == 1
        updated = sales.copy()
        updated.loc[updated.vehicle.eq("Model Y").idxmax(), "sales"] += 1
        monkeypatch.setattr(market, "BASELINE", market._snapshot(updated, "baseline"))
        revised = analysis.overview(**NEV)
        assert revised["kpis"]["total_sales"] == values[0]["kpis"]["total_sales"] + 1
        assert revised["meta"]["version_digest"] != values[0]["meta"]["version_digest"]
        assert scan.call_count == 2
