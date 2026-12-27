"""品牌与车型详情使用公开的历史观测，保留预测接口的权限和身份约束。"""

import csv
import io
import json

import pandas as pd
import pytest

from backend.collection.oweidata import digest
from backend.services import market_brand, market_service

EXTENDED = {"X-NEV-Version": "extended"}
NEV = {"energy_type": "新能源汽车"}
DETAIL = "/api/market/vehicle"
RANKING = "/api/market/ranking"
EXPORT = "/api/market/export.csv"


def test_brand_groups_match_total_and_use_catalogue_not_maker(client):
    params = {**NEV, "dim": "brand", "sort": "vehicles", "page_size": 100}
    result = client.get(RANKING, params=params).json()
    assert result["dim"] == "brand" and "未识别" in result["meta"]["definitions"]["brand"]
    items = list(result["items"])
    for page in range(2, result["pages"] + 1):
        items.extend(client.get(RANKING, params={**params, "page": page}).json()["items"])
    counts = [r["vehicles"] for r in items]
    assert counts == sorted(counts, reverse=True)
    assert len(items) == result["total"]
    total = client.get("/api/market/overview", params=NEV).json()["kpis"]["total_sales"]
    assert sum(item["sales"] for item in items) == total
    brands = {item["name"]: item for item in items}
    assert brands["未识别"]["sales"] > 0
    assert brands["特斯拉"]["sales"] > 0 and "特斯拉中国" not in brands
    params.update(maker="上汽通用五菱", start="2023-01", order="asc")
    filtered = client.get(RANKING, params=params, headers=EXTENDED).json()
    assert {"五菱汽车", "宝骏"} <= {item["name"] for item in filtered["items"]}
    exported = client.get(EXPORT, params=params, headers=EXTENDED)
    rows = list(csv.DictReader(io.StringIO(exported.content.decode("utf-8-sig"))))
    assert [(r["品牌"], int(r["车系数量"]), int(r["区间销量（辆）"])) for r in rows] == [
        (item["name"], item["vehicles"], item["sales"]) for item in filtered["items"]
    ]
    params["q"] = "宝骏"
    match = client.get(RANKING, params=params, headers=EXTENDED).json()
    assert match["total"] == 1
    expected = next(item for item in filtered["items"] if item["name"] == "宝骏")
    assert match["items"][0]["share"] == expected["share"]
    exported = client.get(EXPORT, params=params, headers=EXTENDED)
    assert len(list(csv.DictReader(io.StringIO(exported.content.decode("utf-8-sig"))))) == 1


def test_catalogue_conflicts_remain_unidentified_and_invalid_digest_is_rejected(
    client, tmp_path, monkeypatch
):
    rows = [
        ["1", "Model Y", "特斯拉", "特斯拉中国", ""],
        ["2", "Model Y", "其他", "特斯拉中国", ""],
    ]
    catalogue = tmp_path / "catalogue.json"
    catalogue.write_text(json.dumps([{"rows": rows, "sha256": digest(rows)}]), encoding="utf-8")
    monkeypatch.setattr(market_brand, "BASE_DIR", tmp_path)
    market_brand._brand_index.cache_clear()
    try:
        assert market_brand.brand_name("Model Y", "特斯拉中国") == "未识别"
        assert market_brand.brand_name("Model Y", "未核验的厂商") == "未识别"
        market_brand._brand_index.cache_clear()
        catalogue.write_text(json.dumps([{"rows": rows, "sha256": "0" * 64}]), encoding="utf-8")
        response = client.get(RANKING, params={**NEV, "dim": "brand", "vehicle": "Model Y"})
        assert response.status_code == 503 and "校验失败" in response.json()["detail"]
    finally:
        market_brand._brand_index.cache_clear()


@pytest.mark.parametrize("headers", [{}, EXTENDED])
def test_vehicle_detail_agrees_with_ranking_market_and_real_price(client, headers):
    params = {**NEV, "start": "2025-04"}
    market = client.get("/api/market/overview", params=params, headers=headers).json()
    tesla = next(row for row in market["top_vehicles"] if row["name"] == "Model Y")
    detail = client.get(
        DETAIL,
        params={
            **params,
            "maker": tesla["maker"],
            "vehicle": tesla["name"],
            "variant": tesla["energy_type"],
            "version_digest": market["meta"]["version_digest"],
        },
        headers=headers,
    )
    assert detail.status_code == 200
    data = detail.json()
    assert data["brand"] == "特斯拉" and "汽车之家" in data["brand_source"]
    assert data["maker"] == "特斯拉中国" and data["energy_type"] == "纯电动"
    assert not data["ambiguous"] and data["meta"] == market["meta"]
    assert data["price_range"] == tesla["price_range"]
    assert data["price_month"] == data["monthly"][-1]["month"]
    assert data["scope"]["months"] == tesla["months"]
    kpis = data["kpis"]
    for metric in ("rank", "share", "latest_month", "latest_sales", "mom", "yoy"):
        assert kpis[metric] == tesla[metric]
    assert kpis["market_sales"] == market["kpis"]["total_sales"]
    assert kpis["total_sales"] == tesla["sales"] == sum(point["sales"] for point in data["monthly"])
    last = data["monthly"][-1]
    assert last["market_sales"] == market["kpis"]["latest_sales"]
    assert last["share"] == round(100 * last["sales"] / last["market_sales"], 2)
    month = client.get(
        RANKING,
        params={**params, "start": last["month"], "end": last["month"], "page_size": 100},
        headers=headers,
    ).json()
    assert month["items"][last["rank"] - 1]["name"] == data["vehicle"]
    assert "forecast_values" not in data
    assert client.get("/api/forecast", params={"vehicle": "Model Y"}).status_code == 401


def test_detail_distinguishes_same_name_energy_and_missing_number(client):
    params = {**NEV, "vehicle": "eπ007"}
    assert client.get(DETAIL, params=params).status_code == 409
    assert client.get(DETAIL, params={**params, "start": "2026-05"}).status_code == 409
    missing = client.get(DETAIL, params={**params, "vehicle_id": ""}).json()
    assert missing["maker"] == "奕派科技" and missing["ambiguous"]
    assert missing["scope"]["vehicle_ambiguous"] and missing["vehicle_id"] is None
    rows = client.get(RANKING, params=params).json()["items"]
    variants = [r for r in rows if r["vehicle_id"]]
    assert len(variants) == 2
    for row in variants:
        data = client.get(
            DETAIL,
            params={**params, "vehicle_id": row["vehicle_id"], "variant": row["energy_type"]},
        ).json()
        assert data["kpis"]["total_sales"] == row["sales"]
        assert data["ambiguous"] and data["maker"] == row["maker"]
        assert data["energy_type"] == row["energy_type"]
    merged = client.get(DETAIL, params={**params, "maker": variants[0]["maker"]}).json()
    assert merged["kpis"]["total_sales"] == sum(r["sales"] for r in variants)
    assert client.get(DETAIL, params={**params, "vehicle_id": "999999999"}).status_code == 404


def test_detail_guards_version_scope_and_price_gaps(client):
    frame = market_service.filtered_sales("纯电动")
    frame = (
        frame.loc[frame.vehicle.eq("Model Y")]
        .tail(4)
        .assign(
            price_range=pd.array(["20 - 25", "0.0-0", None, "暂无报价"], dtype="object"),
            month=pd.to_datetime(["2024-03-01", "2024-04-01", "2024-06-01", "2025-03-01"]),
            sales=[10, 0, 40, 50],
        )
    )
    market_service.publish_extended(frame, 0, None)
    params = {**NEV, "vehicle": "Model Y"}
    data = client.get(DETAIL, params=params, headers=EXTENDED).json()
    assert data["price_range"] == "20 - 25" and data["price_month"] == "2024-03"
    assert data["monthly"][1]["share"] is data["monthly"][1]["price_range"] is None
    assert data["monthly"][2]["mom"] is None and data["kpis"]["yoy"] == 400
    assert data["kpis"]["market_vehicles"] == 1
    assert data["kpis"]["rank"] == 1 and data["kpis"]["share"] == 100
    stale = {**params, "version_digest": data["meta"]["version_digest"]}
    assert client.get(DETAIL, params=stale).status_code == 409
    for extra, status in [
        ({"start": "2026-01"}, 404),
        ({"start": "2025-05", "end": "2025-01"}, 400),
        ({"start": "2025-13"}, 422),
        ({"variant": "增程式"}, 404),
        ({"maker": "比亚迪"}, 404),
        ({"version_digest": "bad"}, 422),
        ({"vehicle": "   "}, 400),
    ]:
        assert (
            client.get(DETAIL, params={**params, **extra}, headers=EXTENDED).status_code == status
        )
