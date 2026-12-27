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
    frame = market.RAW_SALES.head(10).assign(
        month=pd.to_datetime(["2025-01-01"] + ["2025-03-01"] * 9),
        energy_type=[" 纯电动 ", "纯电动"] + [" 未匹配 "] * 8,
        sales=0,
    )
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


def test_quality_weights_and_trend_share_the_same_published_sample(client):
    import pandas as pd

    from backend.services import market_service as market

    headers = {"X-NEV-Version": "extended"}
    frame = market.RAW_SALES.head(4).assign(
        month=pd.to_datetime(["2025-01-01", "2025-01-01", "2025-03-01", "2025-04-01"]),
        sales=[20, 80, 0, 100],
        price_range=pd.array([None, "2", " ", "1"], dtype="object"),
        energy_type=["纯电动", "未匹配", "其他", "多种能源/待核验"],
    )
    market.publish_extended(frame, 3, None)
    for energy in ("新能源汽车", "纯电动", "插电式混合动力", "全部能源类型"):
        overview = client.get(
            "/api/overview", headers=headers, params={"energy_type": energy}
        ).json()
        assert overview["all_energy_weighted_rate"] == 10
        assert overview["all_sales_volume"] == 200 and overview["all_energy_matched_sales"] == 20
        assert (
            overview["nev_rows"]
            == overview["energy_unmatched_rows"]
            == overview["pending_verify_rows"]
            == overview["energy_unknown_rows"]
            == 1
        )
        assert overview["all_sales_start"] == "2025-01" and overview["all_sales_end"] == "2025-04"
        assert overview["spec_rows"] == len(market.SPECS) + 3
    quality = client.get("/api/data-quality", headers=headers).json()
    assert quality["coverage"]["weighted_rate"] == 10
    assert quality["continuity"] == {"observed_months": 3, "expected_months": 4, "rate": 75}
    assert quality["coverage"]["missing_months"] == ["2025-02"]
    jan, mar, apr = quality["coverage"]["monthly"]
    assert jan["weighted_rate"] == 20 and jan["match_rate"] == 50
    assert mar["month"] == "2025-03" and mar["total_sales"] == 0 and mar["weighted_rate"] is None
    assert apr["weighted_rate"] == 0
    assert jan["missing_cells"] == mar["missing_cells"] == 1
    assert jan["missing_rate"] == 8.33 and mar["missing_rate"] == 16.67
    assert quality["raw_fields"] is None
    market.publish_extended(frame.iloc[:0], 0, None)
    empty = client.get("/api/data-quality", headers=headers).json()
    assert empty["coverage"]["weighted_rate"] is empty["continuity"]["rate"] is None
    assert empty["usability"]["forecast_series"] == 0


def test_quality_anomaly_details_and_real_model_admission_rules(client, register_login):
    import pandas as pd

    from backend.services import market_service as market

    _, admin = register_login(admin=True)
    headers = {"X-NEV-Version": "extended", **admin}
    months = pd.date_range("2023-01-01", periods=26, freq="MS")
    rows = []
    for name, seq in [
        ("可比较", months[-22:]),
        ("可预测", months[-8:]),
        ("回测", months[:22]),
        ("不足", months[-7:]),
        ("中断", months[:22].append(months[-2:])),
        ("歧义", months[-8:]),
        ("混合", months[-8:]),
    ]:
        for month in seq:
            rows.append(
                [
                    month,
                    1,
                    name,
                    125 if name == "可预测" and month == months[-1] else 10,
                    "厂商",
                    "1",
                    "1",
                    "纯电动",
                ]
            )
    rows.extend(
        [
            [months[-1], 2, "歧义", 3, "厂商", "1", "2", "纯电动"],
            [months[-1], 2, "混合", 8, "厂商", "1", "2", "汽油"],
            [months[-1], 3, "未分类", 5, "厂商", "1", "3", "未匹配"],
        ]
    )
    frame = pd.DataFrame.from_records(rows, columns=market.SALES_COLUMNS + ["energy_type"]).assign(
        energy_note="内部资料 · 纯电动 2023-01 上市月 #123"
    )
    market.publish_extended(frame, 0, None)
    quality = client.get("/api/data-quality", headers=headers).json()
    assert quality["usability"] == {
        "total_series": 8,
        "nev_series": 7,
        "ambiguous_series": 1,
        "unique_series": 6,
        "short_series": 2,
        "stale_series": 1,
        "forecast_series": 3,
        "compare_series": 2,
        "backtest_only_series": 1,
        "unclassified_rows": 1,
    }
    anomalies = {r["kind"]: r for r in quality["anomalies"]}
    assert anomalies["volatility"]["rows"] == 1 and anomalies["volatility"]["sales"] == 125
    assert anomalies["gap"]["rows"] == 1 and anomalies["gap"]["sales"] == 10
    assert anomalies["ambiguous"]["rows"] == 18 and anomalies["multi_rank"]["groups"] == 2
    for kind, item in anomalies.items():
        result = client.get(
            "/api/data-quality/issues",
            headers=headers,
            params={"version_digest": quality["provenance"]["version_digest"], "kind": kind},
        ).json()
        assert result["total"] == (item["groups"] if kind == "multi_rank" else item["rows"])
        for row in result["items"]:
            assert row["issue_note"] and "内部资料" not in row["evidence"]
        if kind == "gap":
            assert (
                "2024-11" in result["items"][0]["issue_note"]
                and "2024-12" in result["items"][0]["issue_note"]
            )


def test_version_management_records_and_access(client, register_login):
    _, admin = register_login(admin=True)
    viewer, headers = register_login()
    endpoint = "/api/admin/data-versions"
    assert client.get(endpoint).status_code == 401
    assert client.get(endpoint, headers=headers).status_code == 403
    assert (
        client.patch(
            f"/api/admin/users/{viewer['id']}", headers=admin, json={"role": "analyst"}
        ).status_code
        == 200
    )
    assert client.get(endpoint, headers=headers).status_code == 403
    versions = client.get(endpoint, headers=admin).json()
    for item in versions["versions"]:
        data = client.get(
            "/api/data-quality", headers={"X-NEV-Version": item["version_key"]}
        ).json()
        assert item["version_digest"] == data["provenance"]["version_digest"]
        assert item["spec_rows"] == data["spec_rows"] and item["sales_rows"] == data["sales_rows"]
        assert item["published_at"] is None
        raw = data["raw_fields"]
        assert (
            raw["total_cells"] == (68678 if item["version_key"] == "baseline" else 68678 + 3076) * 6
        )
        assert raw["missing_cells"] == 52
        assert raw["nonempty_cells"] == raw["total_cells"] - 52
        assert all(
            "教师" not in stage["name"] and ".xlsx" not in stage["source"]
            for stage in data["ingestion"]["stages"]
        )
    records = {r["key"]: r for r in versions["governance"]}
    assert records["may"]["checked"] == 84 and records["may"]["corrected"] == 23
    assert records["groups"]["checked"] == 53 and records["groups"]["corrected"] == 42
    assert records["high"]["checked"] == 45 and records["high"]["corrected"] == 37
    assert records["audited"]["checked"] == 98 and records["audited"]["corrected"] == 49


def test_governance_unknown_results_are_distinct_from_zero(
    client, register_login, tmp_path, monkeypatch
):
    import csv

    from backend.services import quality_service as quality

    _, admin = register_login(admin=True)
    monkeypatch.setattr(quality, "ROOT", tmp_path)

    def read():
        response = client.get("/api/admin/data-versions", headers=admin)
        assert response.status_code == 200
        return {r["key"]: r for r in response.json()["governance"]}

    assert all(
        r["checked"] is None and r["corrected"] is None and r["executed_at"] is None
        for r in read().values()
    )
    path = tmp_path / "evidence/history_check/53组核验明细.csv"
    path.parent.mkdir(parents=True)

    def replace(decision):
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            csv.writer(stream).writerows(
                [["年月", "处理", "结果车型一", "结果车型二"], ["2025-09", decision, "甲", "乙"]]
            )

    replace("")
    entry = read()["groups"]
    assert entry["checked"] == 1 and entry["corrected"] is None and entry["evidence_at"] is None
    replace("编号分列")
    assert read()["groups"]["corrected"] == 0
    replace("补齐车型")
    assert read()["groups"]["corrected"] == 1
