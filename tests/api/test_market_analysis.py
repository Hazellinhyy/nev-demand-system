"""市场总览与市场分析共用口径：筛选、指标、排行和导出必须相互一致。"""

import csv
import io

import pandas as pd
import pytest

from backend.services import market_analysis, market_service

EXTENDED = {"X-NEV-Version": "extended"}
NEV = {"energy_type": "新能源汽车"}


@pytest.mark.parametrize("version", ["baseline", "extended"])
def test_overview_matches_legacy_endpoints_and_sums(client, version):
    headers = {"X-NEV-Version": version}
    new = client.get("/api/market/overview", headers=headers, params=NEV).json()
    legacy = client.get("/api/overview", headers=headers, params=NEV).json()
    assert new["meta"]["version_key"] == legacy["version_key"] == version
    assert new["profile"]["all_sales_rows"] == legacy["all_sales_rows"]
    assert new["meta"]["cutoff"] == client.get("/api/versions").json()[version]
    for field in ("total_sales", "latest_sales", "latest_month"):
        assert new["kpis"][field] == legacy[field]
    monthly = client.get("/api/monthly", headers=headers, params=NEV).json()
    assert [point["month"] for point in new["monthly"]] == monthly["labels"]
    assert [point["sales"] for point in new["monthly"]] == monthly["values"]
    assert sum(point["sales"] for point in new["monthly"]) == new["kpis"]["total_sales"]
    assert sum(item["share"] for item in new["energy"]) == pytest.approx(100, abs=0.025)
    assert sum(item["sales"] for item in new["energy"]) == new["kpis"]["total_sales"]
    assert [item["rank"] for item in new["top_vehicles"]] == list(range(1, 11))
    assert [item["rank"] for item in new["top_makers"]] == list(range(1, 11))
    assert new["top_makers"][0]["sales"] >= new["top_makers"][-1]["sales"] > 0


def test_filters_change_every_metric(client):
    frame = market_service.filtered_sales("新能源汽车")
    frame = frame[
        frame.month.between(pd.Timestamp("2025-01-01"), pd.Timestamp("2025-12-01"))
        & frame.maker.eq("比亚迪")
    ]
    result = client.get(
        "/api/market/overview",
        params={**NEV, "start": "2025-01", "end": "2025-12", "maker": "比亚迪"},
    ).json()
    assert result["kpis"] == {
        "total_sales": int(frame.sales.sum()),
        "latest_month": "2025-12",
        "latest_sales": int(frame.loc[frame.month.eq("2025-12-01")].sales.sum()),
        "vehicle_count": int(frame.vehicle.nunique()),
        "maker_count": 1,
        "mom": result["kpis"]["mom"],
        "yoy": None,
    }
    assert result["scope"] == {
        "start": "2025-01",
        "end": "2025-12",
        "energy_type": "新能源汽车",
        "maker": "比亚迪",
        "vehicle": None,
        "vehicle_ambiguous": False,
        "rows": len(frame),
        "months": 12,
        "start_month": "2025-01",
        "end_month": "2025-12",
    }
    assert (
        result["scope"]["rows"]
        < client.get("/api/market/overview", params=NEV).json()["scope"]["rows"]
    )
    assert all(item["maker"] == "比亚迪" for item in result["top_vehicles"])
    assert [item["name"] for item in result["top_makers"]] == ["比亚迪"]
    # 环比按月度序列末两个点计算，同比因去年同月不在范围内而不计算。
    november, december = result["monthly"][-2:]
    expected = round(100 * (december["sales"] - november["sales"]) / november["sales"], 2)
    assert december["mom"] == result["kpis"]["mom"] == expected
    assert december["yoy"] is None and november["yoy"] is None


def test_vehicle_filter_and_empty_scope(client):
    result = client.get("/api/market/overview", params={**NEV, "vehicle": "Model Y"}).json()
    assert result["scope"]["vehicle"] == "Model Y" and result["kpis"]["vehicle_count"] == 1
    assert result["kpis"]["maker_count"] == 1
    assert result["energy"] == [
        {
            "energy_type": "纯电动",
            "sales": result["kpis"]["total_sales"],
            "vehicles": 1,
            "share": 100.0,
        }
    ]
    empty = client.get("/api/market/overview", params={**NEV, "maker": "不存在的厂商"}).json()
    assert empty["kpis"]["total_sales"] == 0 and empty["monthly"] == []
    assert empty["top_vehicles"] == [] and empty["scope"]["rows"] == 0
    assert empty["meta"]["cutoff"]


def test_invalid_scope_is_rejected(client):
    for params in (
        {"start": "2025-13"},
        {"end": "2025/01"},
        {"start": "2026-01", "end": "2025-01"},
    ):
        response = client.get("/api/market/overview", params=params)
        assert response.status_code in {400, 422}, params
    # 非法维度、排序字段由接口参数校验拦截，同样返回 4xx。
    for path, params in (
        ("/api/market/ranking", {"dim": "region"}),
        ("/api/market/ranking", {"sort": "mape"}),
        ("/api/market/ranking", {"order": "sideways"}),
        ("/api/market/export.csv", {"dim": "users"}),
    ):
        assert client.get(path, params=params).status_code in {400, 422}, params


def test_ranking_paginates_sorts_and_searches(client):
    first = client.get(
        "/api/market/ranking", params={**NEV, "dim": "vehicle", "page_size": 7}
    ).json()
    second = client.get(
        "/api/market/ranking", params={**NEV, "dim": "vehicle", "page_size": 7, "page": 2}
    ).json()
    assert first["total"] == second["total"] > 14
    assert first["pages"] == -(-first["total"] // 7) == second["pages"]
    assert [item["rank"] for item in first["items"]] == list(range(1, 8))
    assert [item["rank"] for item in second["items"]] == list(range(8, 15))

    def identity(item):
        return item["name"], item["maker"], item["vehicle_id"]

    assert not {identity(item) for item in first["items"]} & {
        identity(item) for item in second["items"]
    }
    sales = [item["sales"] for item in first["items"]]
    assert sales == sorted(sales, reverse=True)
    assert round(sum(item["share"] for item in first["items"]), 2) < 100

    ascending = client.get(
        "/api/market/ranking", params={**NEV, "dim": "maker", "order": "asc", "page_size": 3}
    ).json()
    assert [item["sales"] for item in ascending["items"]] == sorted(
        item["sales"] for item in ascending["items"]
    )
    # 缺少同比的记录排在有数值记录之后，而不是被当作 0 参与排序。
    by_yoy = client.get(
        "/api/market/ranking", params={**NEV, "dim": "vehicle", "sort": "yoy", "page_size": 100}
    ).json()["items"]
    values = [item["yoy"] for item in by_yoy]
    # 只要出现缺失值，它之后的记录不能再出现数值。
    seen_missing = False
    for earlier, later in zip(values, values[1:]):
        if earlier is None:
            seen_missing = True
        assert not seen_missing or later is None
        assert earlier is None or later is None or earlier >= later

    found = client.get(
        "/api/market/ranking", params={**NEV, "dim": "vehicle", "q": "Model Y"}
    ).json()
    assert 0 < found["total"] < first["total"]
    assert all("model y" in item["name"].lower() for item in found["items"])
    assert (
        client.get("/api/market/ranking", params={**NEV, "q": "不存在的车系"}).json()["items"] == []
    )
    assert client.get("/api/market/ranking", params=NEV).json()["dim"] == "vehicle"


def test_export_matches_ranking_and_scope(client):
    params = {**NEV, "dim": "vehicle", "start": "2026-01"}
    ranking = client.get("/api/market/ranking", params={**params, "page_size": 100}).json()
    response = client.get("/api/market/export.csv", params=params)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "filename*=UTF-8''" in response.headers["content-disposition"]
    assert response.content.startswith("\ufeff".encode())
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert len(rows) == ranking["total"] > 20
    assert [row["车型"] for row in rows[:100]] == [item["name"] for item in ranking["items"]]
    assert [int(row["区间销量（辆）"]) for row in rows[:100]] == [
        item["sales"] for item in ranking["items"]
    ]
    monthly = client.get("/api/market/export.csv", params={**NEV, "dim": "monthly"})
    points = list(csv.DictReader(io.StringIO(monthly.content.decode("utf-8-sig"))))
    overview = client.get("/api/market/overview", params=NEV).json()["monthly"]
    assert [row["月份"] for row in points] == [point["month"] for point in overview]
    assert [int(row["销量（辆）"]) for row in points] == [point["sales"] for point in overview]
    empty = client.get(
        "/api/market/export.csv", params={**NEV, "dim": "maker", "maker": "不存在的厂商"}
    )
    assert "没有销量记录" in empty.content.decode("utf-8-sig")


def test_empty_ranking_has_valid_pagination_and_maker_vehicle_sort(client):
    for dim in ("maker", "vehicle"):
        empty = client.get(
            "/api/market/ranking",
            params={**NEV, "dim": dim, "maker": "不存在的厂商", "page": 4, "page_size": 7},
        )
        assert empty.status_code == 200
        page = empty.json()
        assert page["items"] == [] and page["total"] == 0
        assert page["page"] == page["pages"] == 1 and page["page_size"] == 7
    params = {**NEV, "dim": "maker", "sort": "vehicles"}
    result = client.get("/api/market/ranking", params=params).json()
    counts = market_service.filtered_sales("新能源汽车").groupby("maker").vehicle.nunique()
    assert [item["vehicles"] for item in result["items"]] == sorted(counts, reverse=True)[:10]
    assert client.get("/api/market/ranking", params={**params, "dim": "vehicle"}).status_code == 400


def test_export_follows_search_sort_and_all_pages(client):
    params = {**NEV, "dim": "vehicle", "q": "比亚迪", "sort": "sales", "order": "asc"}
    response = client.get("/api/market/export.csv", params=params, headers=EXTENDED)
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    result = client.get("/api/market/ranking", params=params, headers=EXTENDED).json()
    assert len(rows) == result["total"] > result["page_size"]
    assert [row["车型"] for row in rows[:10]] == [item["name"] for item in result["items"]]
    assert [row["售价（万元）"] for row in rows[:10]] == [
        item["price_range"] or "" for item in result["items"]
    ]
    assert all("比亚迪" in row["厂商"] or "比亚迪" in row["车型"] for row in rows)
    sales = [int(row["区间销量（辆）"]) for row in rows]
    assert sales == sorted(sales)


def test_vehicle_candidates_follow_market_scope_and_preserve_identity(client):
    frame = market_service.filtered_sales("新能源汽车")
    ambiguous, _ = market_service.vehicle_identity(frame)
    sample = frame.loc[frame.vehicle.isin(ambiguous)].iloc[-1]
    month = sample.month.strftime("%Y-%m")
    params = {**NEV, "start": month, "end": month, "maker": sample.maker}
    found = client.get("/api/vehicles", params={**params, "q": sample.vehicle}).json()["items"]
    assert found and all(item["maker"] == sample.maker for item in found)
    assert all(item["latest_month"] == month for item in found)
    overview = client.get(
        "/api/market/overview", params={**params, "vehicle": sample.vehicle}
    ).json()
    matching = [item for item in found if item["vehicle"] == sample.vehicle]
    assert sum(item["total_sales"] for item in matching) == overview["kpis"]["total_sales"]
    assert all(item["ambiguous"] for item in matching + overview["top_vehicles"])
    assert overview["scope"]["vehicle_ambiguous"]
    maker = client.get(
        "/api/market/ranking", params={**params, "dim": "maker", "vehicle": sample.vehicle}
    ).json()
    assert maker["scope"] == overview["scope"]
    assert client.get("/api/vehicles", params={**params, "maker": "不存在的厂商"}).json() == {
        "items": []
    }
    assert (
        client.get("/api/vehicles", params={"start": "2025-03", "end": "2025-02"}).status_code
        == 400
    )


def test_unordered_months_and_snapshot_consistency_during_publication(client, monkeypatch):
    frame = market_service.filtered_sales("纯电动")
    series = frame.loc[frame.vehicle.eq("Model Y")].iloc[::-1]
    market_service.publish_extended(series, 0, None)
    build_meta = market_analysis._meta

    def publish_after_summary(snapshot, energy_type):
        market_service.publish_extended(series.iloc[1:], 0, None)
        return build_meta(snapshot, energy_type)

    monkeypatch.setattr(market_analysis, "_meta", publish_after_summary)
    result = client.get("/api/market/overview", params=NEV, headers=EXTENDED).json()
    labels = sorted(set(series.month.dt.strftime("%Y-%m")))
    assert result["meta"]["available_months"] == labels
    assert result["scope"]["start_month"] == labels[0]
    assert result["scope"]["end_month"] == result["kpis"]["latest_month"] == labels[-1]
    assert result["kpis"]["latest_sales"] == result["monthly"][-1]["sales"]
    assert result["profile"]["all_sales_rows"] == result["scope"]["rows"] == len(series)
    assert len(market_service.EXTENDED.sales) == len(series) - 1


def test_market_ranking_and_export_reject_changed_snapshot(client):
    overview = client.get("/api/market/overview", params=NEV, headers=EXTENDED).json()
    params = {**NEV, "version_digest": overview["meta"]["version_digest"]}
    for path in ("/api/market/ranking", "/api/market/export.csv"):
        assert client.get(path, params=params, headers=EXTENDED).status_code == 200
        stale = client.get(path, params=params, headers={"X-NEV-Version": "baseline"})
        assert stale.status_code == 409 and "市场数据已更新" in stale.json()["detail"]
