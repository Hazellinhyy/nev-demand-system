"""面向实证分析的榜单名次、末月可比性、分母和可复核导出。"""

import csv
import io

import pytest

from backend.services import market_analysis, market_service

EXTENDED = {"X-NEV-Version": "extended"}
NEV = {"energy_type": "新能源汽车"}
RANK = "/api/market/ranking"
CSV = "/api/market/export.csv"


def _data(client, path=RANK, **options):
    response = client.get(path, params={**NEV, **options}, headers=EXTENDED)
    response.raise_for_status()
    result = response.json()
    assert isinstance(result, dict)
    return result


def _export(client, **options):
    response = client.get(CSV, params={**NEV, **options}, headers=EXTENDED)
    response.raise_for_status()
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))


def test_keyword_and_sort_do_not_turn_one_match_into_the_leader(client):
    name = "吉利几何A"
    found = _data(client, q=name, sort="share", order="asc")
    assert found["total"] == 1
    item = found["items"][0]
    assert item["name"] == name and item["rank"] == 124
    overall = _data(client, page=2, page_size=100)
    assert overall["items"][23] == item
    detail = _data(
        client,
        "/api/market/vehicle",
        vehicle=name,
        maker=item["maker"],
        variant=item["energy_type"],
    )
    assert detail["kpis"]["rank"] == item["rank"]
    assert detail["kpis"]["share"] == item["share"]
    assert detail["market_start"] == found["scope"]["start_month"]
    assert detail["market_end"] == found["scope"]["end_month"]
    assert detail["market_end"] > detail["scope"]["end_month"]
    exported = _export(client, q=name, sort="name")[0]
    assert int(exported["排名"]) == item["rank"]
    assert exported["版本摘要"] == found["meta"]["version_digest"]
    assert exported["榜单搜索"] == name
    assert exported["能源范围"] == "新能源汽车"
    assert int(exported["筛选范围总销量（辆）"]) == detail["kpis"]["market_sales"]


def test_shared_calendar_month_retains_prior_observations_without_backfill(client):
    found = _data(client, q="海狮06新能源")
    item = next(r for r in found["items"] if r["last_observation"] == "2025-10")
    assert item["last_observed_sales"] == 26011
    assert item["latest_month"] == found["scope"]["end_month"] == "2026-10"
    assert item["latest_sales"] is item["mom"] is item["yoy"] is None
    top = _data(client, sort="latest_sales", page_size=100)["items"]
    assert all(r["last_observation"] == "2026-10" and r["latest_sales"] is not None for r in top)
    assert [r["latest_sales"] for r in top] == sorted(
        (r["latest_sales"] for r in top), reverse=True
    )
    record = next(r for r in _export(client, q="海狮06新能源") if r["最近观测月"] == "2025-10")
    assert record["末月"] == "2026-10" and record["末月销量（辆）"] == ""
    assert record["最近观测销量（辆）"] == "26011"
    assert record["末月同比（%）"] == record["末月环比（%）"] == ""
    historical = _data(client, q="海狮06新能源", end="2025-10")["items"]
    assert any(r["latest_sales"] == 26011 and r["latest_month"] == "2025-10" for r in historical)


def test_unassigned_brand_keeps_full_denominator_and_does_not_take_a_rank(client):
    sales = _data(client, "/api/market/overview")["kpis"]["total_sales"]
    rows = _export(client, dim="brand")
    unknown = next(r for r in rows if r["品牌"] == "未识别")
    assert unknown["排名"] == "" and int(unknown["区间销量（辆）"]) > 0
    assert _data(client, dim="brand", q="未识别")["items"][0]["rank"] is None
    assert [int(r["排名"]) for r in rows if r["排名"]] == list(range(1, len(rows)))
    assert sum(int(r["区间销量（辆）"]) for r in rows) == sales
    assert sum(float(r["市场份额（%）"]) for r in rows) == pytest.approx(100)


def test_share_sort_uses_sales_before_rounding_and_full_precision_csv(client):
    rows = _export(client, sort="share", order="asc")
    volumes = [int(r["区间销量（辆）"]) for r in rows]
    assert volumes == sorted(volumes)
    assert any(0 < float(r["市场份额（%）"]) < 0.005 for r in rows)
    assert sum(float(r["市场份额（%）"]) for r in rows) == pytest.approx(100)
    for r in rows:
        assert float(r["市场份额（%）"]) == pytest.approx(
            100 * int(r["区间销量（辆）"]) / int(r["筛选范围总销量（辆）"])
        )
    filtered = _export(
        client,
        dim="energy",
        start="2025-04",
        end="2025-06",
        maker="特斯拉中国",
        vehicle="Model Y",
    )
    assert filtered[0]["厂商筛选"] == "特斯拉中国" and filtered[0]["车型筛选"] == "Model Y"
    assert filtered[0]["筛选起月"] == "2025-04" and filtered[0]["筛选止月"] == "2025-06"
    assert filtered[0]["筛选范围总销量（辆）"] == filtered[0]["销量（辆）"]


@pytest.mark.parametrize("dim", ["vehicle", "maker", "brand"])
def test_rank_is_independent_of_display_order(client, dim):
    # 用年度比较能覆盖的实际销量片段，按各字段双向排序。同一名次必须指向同一对象。
    frame = market_service.scoped_rows(
        start="2025-10",
        snapshot=market_service.EXTENDED,
        identify=True,
        **NEV,
    )
    page_size = len(frame)
    records = market_analysis._rank(frame, dim)
    default = market_analysis._page(records, dim, page_size=page_size)["items"]
    by_rank = {item["rank"]: item for item in default}
    assert len(by_rank) == len(default)
    fields = set(market_analysis.RANK_SORTS)
    if dim != "vehicle":
        fields.add("vehicles")
    for sort in sorted(fields):
        for order in ("asc", "desc"):
            rows = market_analysis._page(records, dim, sort=sort, order=order, page_size=page_size)[
                "items"
            ]
            assert {item["rank"]: item for item in rows} == by_rank
            values = [item[sort] for item in rows if item[sort] is not None]
            assert all(item[sort] is None for item in rows[len(values) :])
            assert values == sorted(
                values, key=str.lower if sort == "name" else None, reverse=order == "desc"
            )


def test_zero_observation_is_distinct_from_no_record(client):
    # 临时副本构造同销量顺位和缺月边界。检验确有零销量时可计算下降 100%，缺月则不可计算。
    frame = market_service.scoped_rows(
        start="2026-09", snapshot=market_service.EXTENDED, identify=True, **NEV
    )
    sample = frame.loc[frame.vehicle.isin(["Model Y", "星愿"])].copy()
    sample = sample.loc[~(sample.vehicle.eq("星愿") & sample.month.eq("2026-10-01"))].copy()
    sample["sales"] = sample.month.eq("2026-09-01").astype(int)
    result = market_analysis._page(
        market_analysis._rank(sample, "vehicle"), "vehicle", sort="latest_sales", order="asc"
    )
    zero, missing = result["items"]
    assert zero["latest_sales"] == 0 and zero["mom"] == -100
    assert missing["latest_sales"] is None and missing["mom"] is None
    reverse = market_analysis._page(
        market_analysis._rank(sample.iloc[::-1], "vehicle"), "vehicle", sort="name", order="desc"
    )
    assert reverse["items"] == [missing, zero]
