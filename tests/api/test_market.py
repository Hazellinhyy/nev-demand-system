def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["months"] == 137


def test_nev_filter_overview(client):
    r = client.get("/api/overview", params={"energy_type": "新能源汽车"})
    assert r.status_code == 200
    assert r.json()["total_sales"] > 0


def test_monthly_series(client):
    r = client.get("/api/monthly", params={"energy_type": "新能源汽车"})
    assert r.status_code == 200
    assert len(r.json()["labels"]) >= 100
    assert r.json()["labels"] == sorted(r.json()["labels"])


def test_overview_coverage_always_measures_complete_published_version(client):
    for version, rows, matched, nev, unclassified, expected in [
        ("baseline", 68641, 45681, 15231, 22960, 66.55),
        ("extended", 71717, 48161, 17014, 23556, 67.15),
    ]:
        headers = {"X-NEV-Version": version}
        quality = client.get("/api/data-quality", headers=headers).json()
        coverage = quality["coverage"]
        assert coverage["unclassified_rows"] == unclassified
        assert coverage["nev_rows"] == nev
        for field in (
            "total_rows",
            "matched_rows",
            "nev_rows",
            "unknown_rows",
            "pending_rows",
            "unmatched_rows",
        ):
            assert sum(item[field] for item in coverage["monthly"]) == coverage[field]
        assert sum(item["rows"] for item in coverage["reasons"]) == unclassified
        assert all(item["rows"] > 1 for item in coverage["top_vehicles"])
        stages = quality["ingestion"]["stages"]
        assert stages[0]["input_rows"] == 68678
        assert stages[0]["dropped_rows"] == 37
        assert sum(stage["output_rows"] for stage in stages) == rows
        assert quality["history"] == {"applicable": True, "may_checked_rows": 84}
        for energy, scope, rate in [
            ("全部能源类型", rows, expected),
            ("新能源汽车", nev, 100),
            ("未匹配", coverage["unmatched_rows"], 0),
            ("无结果", 0, None),
        ]:
            overview = client.get(
                "/api/overview", headers=headers, params={"energy_type": energy}
            ).json()
            assert overview["version_digest"] == quality["provenance"]["version_digest"]
            assert overview["scope_rows"] == scope
            assert overview["all_sales_rows"] == coverage["total_rows"] == rows
            assert overview["all_energy_matched_rows"] == coverage["matched_rows"] == matched
            assert overview["all_energy_match_rate"] == quality["energy_match_rate"] == expected
            assert overview["match_rate"] == overview["energy_matched_ratio"] == rate


def test_monthly_coverage_uses_row_weights_and_skips_unobserved_months(client):
    import pandas as pd

    from backend.services import market_service as market

    headers = {"X-NEV-Version": "extended"}
    frame = market.RAW_SALES.head(10).copy()
    frame["month"] = pd.to_datetime(["2025-01-01"] + ["2025-03-01"] * 9)
    frame["energy_type"] = [" 纯电动 ", "纯电动"] + [" 未匹配 "] * 8
    frame["sales"] = 0
    market.publish_extended(frame, 0, None)
    quality = client.get("/api/data-quality", headers=headers).json()
    coverage = quality["coverage"]
    assert quality["energy_match_rate"] == coverage["match_rate"] == 20
    assert [m["matched_rows"] for m in coverage["monthly"]] == [1, 1]
    assert [m["total_rows"] for m in coverage["monthly"]] == [1, 9]
    assert coverage["missing_months"] == ["2025-02"]
    assert quality["ingestion"]["unavailable"] and not quality["ingestion"]["stages"]
    data = client.get("/api/overview?energy_type=新能源汽车", headers=headers).json()
    assert data["scope_rows"] == 2 and data["total_sales"] == 0
    assert data["match_rate"] == 100 and data["all_energy_match_rate"] == 20
    market.publish_extended(frame.iloc[2:], 0, None)
    overview = client.get("/api/overview?energy_type=新能源汽车", headers=headers).json()
    assert overview["scope_rows"] == 0 and overview["match_rate"] is None
    assert overview["all_energy_match_rate"] == 0
    market.publish_extended(frame.iloc[:0], 0, None)
    assert client.get("/api/overview", headers=headers).json()["all_energy_match_rate"] is None
