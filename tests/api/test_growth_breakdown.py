"""增长拆解按页面的筛选、版本与样本导出，不能把缺测或不同月份混在一起。"""

import csv
import io

import pytest

NEV = {"energy_type": "新能源汽车"}
EXTENDED = {"X-NEV-Version": "extended"}
OVERVIEW = "/api/market/overview"
EXPORT = "/api/market/export.csv"


def test_growth_uses_version_and_same_denominator(client):
    for version, month in (("baseline", "2026-05"), ("extended", "2026-10")):
        data = client.get(OVERVIEW, params=NEV, headers={"X-NEV-Version": version}).json()
        for key in ("mom", "yoy"):
            result = data["growth"][key]
            assert result["month"] == month
            assert result["sales"] == data["kpis"]["latest_sales"]
            assert round(result["growth_pct"], 2) == data["kpis"][key]
            for group in (result, result["matched"]["breakdown"]):
                items = group["items"]
                assert sum(r["sales"] or 0 for r in items) == group["sales"]
                assert sum(r["base_sales"] or 0 for r in items) == group["base_sales"]
                assert sum(r["contribution_pp"] for r in items) == pytest.approx(
                    group["growth_pct"], abs=0.00001
                )


@pytest.mark.parametrize("sample,delta,base", [("all", 889, 1043797), ("matched", -3505, 1041900)])
def test_growth_csv_reproduces_selected_sample(client, sample, delta, base):
    params = {**NEV, "start": "2026-09", "end": "2026-10"}
    data = client.get(OVERVIEW, params=params, headers=EXTENDED).json()
    assert data["growth"]["yoy"]["base_sales"] is None
    assert data["growth"]["yoy"]["matched"] is None
    options = {**params, "dim": "growth", "comparison": "mom", "sample": sample}
    digest = data["meta"]["version_digest"]
    response = client.get(EXPORT, params={**options, "version_digest": digest}, headers=EXTENDED)
    assert response.status_code == 200
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert all(row["版本摘要"] == digest and row["可对照车系数"] == "352" for row in rows)
    entry = next(row for row in rows if row["能源类型"] == "插电式混合动力")
    assert int(entry["销量增减（辆）"]) == delta
    assert int(entry["基期样本总销量（辆）"]) == base
    assert float(entry["增长贡献（百分点）"]) == pytest.approx(100 * delta / base, abs=1e-6)
    assert client.get(EXPORT, params={**options, "version_digest": "0" * 64}).status_code == 409


def test_growth_never_substitutes_another_month_or_cohort(client):
    params = {**NEV, "vehicle": "Model Y", "end": "2026-11"}
    result = client.get(OVERVIEW, params=params, headers=EXTENDED).json()["growth"]["mom"]
    assert result["month"] == "2026-11" and result["sales"] is None
    assert result["base_sales"] == 7807 and result["growth_pct"] is None
    assert result["matched"] is None
    for value, status in (("matched", 400), ("unknown", 422)):
        response = client.get(EXPORT, params={**params, "dim": "growth", "sample": value})
        assert response.status_code == status
