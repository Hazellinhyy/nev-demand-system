"""使用随包的真实销量核对候选、筛选、榜单、详情和 CSV 的车系口径。"""

import csv
import io

import pytest

from backend.services import market_service

EXTENDED = {"X-NEV-Version": "extended"}
NEV = {"energy_type": "新能源汽车"}


@pytest.mark.parametrize("version", ["baseline", "extended"])
def test_vehicle_spelling_from_candidate_through_export(client, version):
    headers = {"X-NEV-Version": version}
    sales = (market_service.BASELINE if version == "baseline" else market_service.EXTENDED).sales
    expected = sales.loc[sales.vehicle.eq("Model Y")]
    assert not expected.empty and set(expected.energy_type) == {"纯电动"}
    total = int(expected.sales.sum())
    keyword = "ｍＯＤＥＬｙ"
    options = client.get("/api/vehicles", params={**NEV, "q": keyword}, headers=headers).json()
    candidate = next(c for c in options["items"] if c["vehicle"] == "Model Y")
    assert candidate["total_sales"] == total

    params = {**NEV, "vehicle": " model y ", "maker": candidate["maker"]}
    overview = client.get("/api/market/overview", params=params, headers=headers).json()
    assert overview["scope"]["vehicle"] == "Model Y"
    assert overview["kpis"]["total_sales"] == total
    assert len(overview["monthly"]) == expected.month.nunique()
    detail = client.get(
        "/api/market/vehicle", params={**params, "vehicle": "ModelY"}, headers=headers
    ).json()
    assert detail["vehicle"] == "Model Y"
    assert detail["kpis"]["total_sales"] == total

    query = {
        **params,
        "dim": "vehicle",
        "q": keyword,
        "version_digest": overview["meta"]["version_digest"],
    }
    ranking = client.get("/api/market/ranking", params=query, headers=headers).json()
    assert ranking["scope"] == overview["scope"]
    assert ranking["items"] == overview["top_vehicles"]
    exported = client.get("/api/market/export.csv", params=query, headers=headers)
    (row,) = csv.DictReader(io.StringIO(exported.content.decode("utf-8-sig")))
    assert row["车型"] == row["车型筛选"] == "Model Y"
    assert row["榜单搜索"] == keyword and "筛选内占比" in row["份额口径"]
    assert int(row["区间销量（辆）"]) == int(row["筛选范围总销量（辆）"]) == total


def test_alias_and_name_collision_do_not_select_another_identity(client):
    # 同一历史简称在两个版本中的含义不同，优先匹配本版本存在的实际名称。
    for version, canonical in [("baseline", "魏牌 高山新能源"), ("extended", "魏牌 高山")]:
        response = client.get(
            "/api/market/overview",
            params={"vehicle": "魏牌高山"},
            headers={"X-NEV-Version": version},
        ).json()
        assert response["scope"]["vehicle"] == canonical
        assert {item["name"] for item in response["top_vehicles"]} == {canonical}

    # 在隔离快照中模拟未来导入两个只差空格的不同名称。即使筛选的月份排除了其中一行，
    # 也不能把输入自动匹配到另外一个车系。
    sales = market_service.get_extended_sales()
    rows = sales.loc[sales.vehicle.eq("Model Y")].sort_values("month").iloc[:2].copy()
    rows.loc[rows.index[0], "vehicle"] = "ModelY"
    market_service.publish_extended(rows, 0, None)
    params = {"vehicle": "model y", "start": rows.month.iloc[1].strftime("%Y-%m")}
    for path in ("overview", "ranking", "vehicle", "export.csv"):
        result = client.get("/api/market/" + path, params=params, headers=EXTENDED)
        assert result.status_code == 409 and "准确名称" in result.json()["detail"]
    exact = client.get("/api/market/overview", params={"vehicle": "Model Y"}, headers=EXTENDED)
    assert exact.json()["scope"]["rows"] == 1


@pytest.mark.parametrize("version", ["baseline", "extended"])
def test_legacy_energy_distribution_keeps_every_category(client, version):
    headers = {"X-NEV-Version": version}
    distribution = client.get("/api/energy-distribution", headers=headers).json()
    overview = client.get("/api/market/overview", headers=headers).json()
    expected = {r["energy_type"]: (r["sales"], r["vehicles"]) for r in overview["energy"]}
    observed = dict(
        zip(distribution["labels"], zip(distribution["sales"], distribution["vehicles"]))
    )
    assert observed == expected
    assert sum(distribution["sales"]) == overview["kpis"]["total_sales"]
