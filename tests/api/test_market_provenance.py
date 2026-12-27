"""数据来源、历史核验范围和运行中切换的回归测试。"""

import csv
import hashlib
import io
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import openpyxl
import pytest

from backend.core import config
from backend.core.database import db_conn
from backend.domain import forecasting
from backend.services import forecast_service
from backend.services import market_service as market
from backend.services import quality_service as quality
from backend.services import update_worker as update_center

PARAMS = {"vehicle": "Model Y", "energy_type": "新能源汽车", "horizon": 3}
EXTENDED = {"X-NEV-Version": "extended"}


def _predict(values, horizon):
    return np.ones(horizon), "test", None


def _source(client, headers):
    response = client.get("/api/data-quality", headers=headers)
    assert response.status_code == 200
    return response.json()["provenance"]


def test_versions_share_provenance_across_predictions_and_exports(
    client, register_login, monkeypatch
):
    _, auth = register_login(admin=True)
    monkeypatch.setattr(forecasting, "fit_forecast", _predict)
    monkeypatch.setattr(
        forecasting, "_predict_named", lambda values, steps, name, issues: np.ones(steps)
    )
    versions = client.get("/api/versions").json()
    assert versions["baseline_specs"] == len(market.SPECS)
    digests = set()
    for key, headers in (("baseline", auth), ("extended", {**auth, **EXTENDED})):
        source = _source(client, headers)
        digest = source["version_digest"]
        assert len(digest) == 64
        digests.add(digest)
        assert source["active_version"] == key
        assert source["cutoff_month"] == versions[key]
        assert source["spec_revision"] == (
            versions["spec_revision"] if key == "extended" else "baseline"
        )
        for path in ("overview", "forecast", "compare"):
            data = client.get(f"/api/{path}", headers=headers, params=PARAMS).json()
            assert data["version"] == source["data_label"]
            assert data["spec_revision"] == source["spec_revision"]
            assert data["version_digest"] == digest
            assert data["source_digest"] == source["sales_source_sha256"][:12]
            assert data["specs_file_digest"] == source["specs_source_sha256"]
            assert data["published_snapshots"] == source["published_snapshots"]
            assert data["spec_digest"] == source["spec_digest"]
        assert data["base_file_digest"] == source["sales_source_sha256"]
        assert (
            source["sales_source_sha256"]
            == hashlib.sha256(config.SALES_FILE.read_bytes()).hexdigest()
        )
        assert (
            source["specs_source_sha256"]
            == hashlib.sha256(config.SPECS_FILE.read_bytes()).hexdigest()
        )
        report = client.get("/api/experiment/report.md", params=PARAMS, headers=headers).text
        assert digest in report and data["input_digest"] in report
        excel = client.get("/api/experiment/export.xlsx", params=PARAMS, headers=headers)
        book = openpyxl.load_workbook(io.BytesIO(excel.content))
        conditions = list(book["实验条件"].values)[1]
        assert digest in conditions and data["input_digest"] in conditions
    assert len(digests) == 2


@pytest.mark.parametrize("path", ["forecast", "compare"])
def test_reload_does_not_mix_prediction_and_metadata(path, client, register_login, monkeypatch):
    _, auth = register_login(admin=True)
    original = _source(client, EXTENDED)
    baseline = _source(client, {})
    extract = forecast_service.extract_last_contiguous_series

    def publish_while_predicting(frame):
        with db_conn() as conn:
            conn.execute("DELETE FROM ev_snapshots WHERE month='2026-10' AND state='已入库'")
            conn.execute("DELETE FROM ah_active")
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(update_center.reload_view).result(timeout=30)
        return extract(frame)

    monkeypatch.setattr(
        forecast_service, "extract_last_contiguous_series", publish_while_predicting
    )
    monkeypatch.setattr(forecasting, "fit_forecast", _predict)
    monkeypatch.setattr(
        forecasting, "_predict_named", lambda values, steps, name, issues: np.ones(steps)
    )
    response = client.get(f"/api/{path}", params=PARAMS, headers={**auth, **EXTENDED})
    assert response.status_code == 200
    result = response.json()
    next_source = _source(client, EXTENDED)
    assert next_source["cutoff_month"] == "2026-09"
    assert next_source["spec_revision"] != original["spec_revision"]
    assert result["history_labels"][-1] == result["as_of"] == "2026-10"
    assert result["observations"][-1]["月份"] == "2026-10"
    assert result["version"] == original["data_label"]
    assert result["spec_revision"] == original["spec_revision"]
    assert result["version_digest"] == original["version_digest"] != next_source["version_digest"]
    assert baseline == _source(client, {})


def test_history_counts_use_checklists_and_do_not_follow_live_counts(tmp_path, monkeypatch):
    data = quality.get_data_quality()["version_diff"]
    assert data["may_2026_reconciled_cells"] == 42
    assert data["may_2026_reconciled_rows"] == 23
    assert data["history_53_groups_reconciled"] == 53
    assert data["high_45_outliers_reconciled"] == 45
    assert "2026-05" in data["historical_scope"] and "2026-09" in data["historical_scope"]
    for name in (
        "may/五月84条逐行核验.csv",
        "history_check/53组核验明细.csv",
        "high_sales/45条高值核验.csv",
    ):
        with (config.ROOT / "evidence" / name).open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        target = tmp_path / "evidence" / name
        target.parent.mkdir(parents=True)
        with target.open("w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows(rows[:2])
    monkeypatch.setattr(quality, "ROOT", tmp_path)
    changed = quality.get_data_quality()["version_diff"]
    assert changed["may_2026_reconciled_cells"] == changed["may_2026_reconciled_rows"] == 0
    assert changed["history_53_groups_reconciled"] == changed["high_45_outliers_reconciled"] == 1
    target.unlink()
    assert quality.get_data_quality()["version_diff"]["high_45_outliers_reconciled"] is None


def test_empty_parameter_check_is_not_a_perfect_score():
    with db_conn() as conn:
        conn.execute("DELETE FROM ah_active")
        conn.execute("DELETE FROM ah_pages")
    data = quality.get_data_quality()
    assert data["spec_validation_pass_rate"] is None
    assert data["live_validation"]["pass_rate"] is None
    assert data["live_validation"]["evaluated_spec_count"] == 0


def test_version_delta_uses_business_identity_and_counts_occurrences():
    import pandas as pd

    def frame(rows):
        return pd.DataFrame.from_records(rows, columns=market.SALES_COLUMNS)

    old = frame(
        [
            ("2026-01", 1, "小车", 42, "甲", "1-2", "100"),
            ("2026-01", 2, "小车", 40, "甲", "1-2", "101"),
            ("2026-01", 3, "Model Y", 39, "乙", "1-2", ""),
            ("2026-01", 4, "Model Y", 39, "乙", "1-2", None),
        ]
    )
    current = frame(
        [
            ("2026-01", 3, "小车", 42, "甲", "1-2", 100.0),
            ("2026-01", 2, "小车", 40, "甲", "1-2", "102"),
            ("2026-01", 1, "model y", 41, "乙", "1-2", None),
            ("2026-01", 4, "Model Y", 39, "乙", "1-2", ""),
        ]
    )
    assert quality._changes(old, current) == {
        "added_rows": 1,
        "deleted_rows": 1,
        "rank_changed_rows": 1,
        "revised_rows": 1,
    }
    changed = old.copy()
    changed.loc[3, "maker"] = "丙"
    assert quality._changes(old, changed) == {
        "added_rows": 1,
        "deleted_rows": 1,
        "rank_changed_rows": 0,
        "revised_rows": 0,
    }
    changed = old.copy()
    changed.loc[1, "rank"] = 8
    assert quality._changes(old, changed) == {
        "added_rows": 0,
        "deleted_rows": 0,
        "rank_changed_rows": 1,
        "revised_rows": 0,
    }


def test_missing_values_unknown_energy_and_no_sales(client):
    frame = market.RAW_SALES.head(6).copy()
    frame["energy_type"] = ["纯电动", "未匹配", "多种能源/待核验", None, "未知类别", "  "]
    frame["price_range"] = ["1", "2", " ", None, "3", "4"]
    frame.loc[frame.index[0], "maker"] = "  "
    market.publish_extended(frame, 0, None)
    data = client.get("/api/data-quality", headers=EXTENDED).json()
    assert data["missing_cells"] == 3
    fields = data["field_quality"]
    assert fields["nonempty_cells"] == 33 and fields["total_cells"] == 36
    assert fields["missing_rows"] == 3
    overview = client.get("/api/overview?energy_type=新能源汽车", headers=EXTENDED).json()
    assert overview["scope_rows"] == 1 and overview["match_rate"] == 100
    assert overview["all_energy_match_rate"] == data["coverage"]["match_rate"] == 16.67
    assert data["completeness_rate"] == round(33 / 36 * 100, 2)
    assert (
        data["energy_matched_rows"]
        == data["pending_verify_rows"]
        == data["energy_unmatched_rows"]
        == 1
    )
    assert data["energy_unknown_rows"] == 3
    assert data["energy_match_rate"] == round(100 / 6, 2)
    market.publish_extended(frame.iloc[:0], 0, None)
    empty = client.get("/api/data-quality", headers=EXTENDED).json()
    assert empty["energy_match_rate"] is empty["completeness_rate"] is None
    assert empty["sales_rows"] == 0
    assert empty["month_range"] == [None, None]
    assert empty["provenance"]["cutoff_month"] is None


def test_only_last_evaluated_spec_page_counts():
    with db_conn() as conn:
        conn.execute("DELETE FROM ah_active")
        conn.execute("DELETE FROM ah_pages")
        conn.execute("DELETE FROM ev_snapshots")
        conn.executemany(
            "INSERT INTO ah_pages(sid,status,issue) VALUES(?,?,?)",
            [
                ("1", "异常隔离", 6),
                ("1", "异常隔离", 2),
                ("1", "待审核", 12),
                ("2", "异常隔离", 1),
                ("2", "仅对照", 0),
            ],
        )
        conn.execute("INSERT INTO ev_snapshots(state) VALUES('异常隔离')")
    result = quality.get_data_quality()
    assert result["identity_conflict_count"] == 2
    assert result["isolated_snapshot_count"] == 2
    assert result["spec_validation_pass_rate"] == 0
    live = result["live_validation"]
    assert live["issue_spec_count"] == 2 and live["pass_rate"] == 0
    assert live["isolated_sales_snapshots"] == live["isolated_spec_pages"] == 1
    with db_conn() as conn:
        conn.execute("INSERT INTO ah_active(specid, sid) VALUES('4', '3')")
    assert quality.get_data_quality()["spec_validation_pass_rate"] == 33.33


def test_published_inputs_and_saved_reports_survive_replacement(
    client, register_login, monkeypatch
):
    _, auth = register_login(admin=True)
    auth.update(EXTENDED)
    monkeypatch.setattr(
        forecasting, "_predict_named", lambda values, steps, name, issues: np.ones(steps)
    )
    comparison = client.get("/api/compare", headers=auth, params=PARAMS).json()
    assert len(comparison["published_snapshots"]) == 5
    assert all(len(v) == 64 for v in comparison["published_snapshots"].values())
    assert len(comparison["spec_digest"]) == 64
    body = {"comparison": comparison}
    runs = "/api/forecast-runs"
    rid = client.post(runs, headers=auth, json=body).json()["id"]
    url = f"{runs}/{rid}"
    original = client.get(url + "/report.md", headers=auth).content
    assert comparison["version_digest"].encode() in original
    with db_conn() as conn:
        conn.execute("DELETE FROM ev_snapshots WHERE state='已入库'")
        conn.execute("DELETE FROM ah_active")
    update_center.reload_view()
    now = _source(client, auth)
    assert now["published_snapshots"] == {} and now["spec_revision"] == "baseline"
    assert now["version_digest"] != comparison["version_digest"]
    expired = client.post(runs, headers=auth, json=body)
    assert expired.status_code == 409 and "重新对比" in expired.json()["detail"]
    market.publish_extended(market.RAW_SALES.iloc[:0], 0, None)
    missing = client.post(runs, headers=auth, json=body)
    assert missing.status_code == 409 and "重新对比" in missing.json()["detail"]
    assert client.get(url + "/report.md", headers=auth).content == original
    child = client.post(url + "/rerun", headers=auth).json()["id"]
    config = client.get(f"{runs}/{child}", headers=auth).json()["config"]
    assert child != rid and config["parent_id"] == rid
    for key in ("version_digest", "input_digest", "spec_digest", "published_snapshots"):
        assert config[key] == comparison[key]


def test_custom_workbook_is_loaded_and_identified_by_content(tmp_path):
    import os
    import subprocess
    import sys

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "车型销量汇总"
    sheet.append(["年月", "排名", "车型", "销量", "厂商", "售价（万元）", "车型ID"])
    for year in (2024, 2025):
        for month in range(1, 13):
            sheet.append([f"{year}-{month:02d}", 1, "独立样本", month, "厂商", "1-2", "42"])
    sheet.append(["无效日期", 3, "未知", None, None, "", None])
    sheet.append(["2024-03", None, "其他", 4, None, "   ", "81"])
    path = tmp_path / "销量.xlsx"
    workbook.save(path)
    env = {
        **os.environ,
        "SALES_FILE": str(path),
        "NEV_DB_FILE": str(tmp_path / "test.db"),
        "NEV_UPLOAD_DIR": str(tmp_path / "uploads"),
        "NEV_UPDATES_DIR": str(tmp_path / "updates"),
        "NEV_BACKUP_DIR": str(tmp_path / "backups"),
        "NEV_LOG_DIR": str(tmp_path / "logs"),
    }
    check = """
import hashlib
import numpy as np
from backend.core.config import SALES_FILE
from backend.core.database import db_conn
from backend.db.migrator import run_migrations
from backend.domain import forecasting
from backend.services.forecast_service import get_forecast
from backend.services.experiment_service import run_compare_models
from backend.services.quality_service import get_data_quality
with db_conn() as conn:
    run_migrations(conn)
sha = hashlib.sha256(SALES_FILE.read_bytes()).hexdigest()
SALES_FILE.write_bytes(b"replaced after startup")
forecasting.fit_forecast = lambda values, steps: (np.ones(steps), "test", None)
forecasting._predict_named = lambda values, steps, name, issues: np.ones(steps)
forecast = get_forecast("独立样本")
comparison = run_compare_models("独立样本")
quality = get_data_quality()
source = quality["provenance"]
assert quality["history"]["applicable"] is False
stage, = quality["ingestion"]["stages"]
assert stage["input_rows"] == 26 and stage["output_rows"] == 25
assert stage["invalid_month_rows"] == stage["invalid_sales_rows"] == stage["dropped_rows"] == 1
assert stage["missing_by_field"]["maker"] == 2 and stage["maker_filled_rows"] == 1
fields = quality["field_quality"]
assert fields["placeholder_maker_rows"] == 1 and fields["missing_rows"] == 1
assert fields["missing_cells"] == 2 and fields["missing_by_field"]["rank"] == fields["missing_by_field"]["price_range"] == 1
assert forecast["history_values"] == comparison["history_values"] == list(range(1, 13)) * 2
assert forecast["source_digest"] == comparison["source_digest"] == source["source_digest"] == sha[:12]
assert forecast["base_file_digest"] == comparison["base_file_digest"] == source["sales_source_sha256"] == sha
assert forecast["version_digest"] == comparison["version_digest"] == source["version_digest"]
assert "不适用" in quality["version_diff"]["historical_scope"]
assert quality["version_diff"]["may_2026_reconciled_rows"] is None
assert quality["version_diff"]["history_53_groups_reconciled"] is None
assert quality["version_diff"]["high_45_outliers_reconciled"] is None
"""
    subprocess.run([sys.executable, "-c", check], env=env, check=True, cwd=config.ROOT)


@pytest.mark.parametrize("field", ["maker", "vehicle_id", "month"])
def test_same_name_ambiguous_vehicle_is_not_summed(client, register_login, field):
    _, auth = register_login(admin=True)
    frame = market.RAW_SALES.loc[market.RAW_SALES.vehicle.eq("Model Y")].copy()
    frame.loc[frame.index[0], field] = {
        "maker": "另一厂商",
        "vehicle_id": "9999999",
        "month": frame.month.iloc[1],
    }[field]
    market.publish_extended(frame, 0, None)
    for url in (
        "/api/vehicles?q=Model%20Y",
        "/api/top",
        f"/api/top?month={frame.month.max():%Y-%m}",
    ):
        items = client.get(url, headers=EXTENDED).json()["items"]
        assert items and all(item["ambiguous"] for item in items)
    for path in ("forecast", "compare"):
        response = client.get(f"/api/{path}", params=PARAMS, headers={**auth, **EXTENDED})
        assert response.status_code == 409
        assert "同名车系" in response.json()["detail"]


def test_quality_issue_scope_pagination_roles_and_changed_version(client, register_login):
    _, admin = register_login(admin=True)
    _, viewer = register_login()
    path = "/api/data-quality/issues"
    summary = client.get("/api/data-quality", headers=EXTENDED).json()
    params = {"version_digest": summary["provenance"]["version_digest"]}
    assert client.get(path, headers=EXTENDED, params=params).status_code == 401
    assert client.get(path, headers={**EXTENDED, **viewer}, params=params).status_code == 403
    headers = {**EXTENDED, **admin}
    assert client.get(path, headers=headers, params={**params, "page_size": 101}).status_code == 422
    assert (
        client.get(path, headers=headers, params={**params, "month": "2024-13"}).status_code == 422
    )
    for kind in ("unmatched", "pending", "unknown", "unclassified"):
        page = client.get(path, headers=headers, params={**params, "kind": kind}).json()
        assert page["total"] == summary["coverage"][kind + "_rows"]
        assert len(page["items"]) == min(page["total"], 20)
    first = page["items"][0]
    assert not first["included_in_nev"] and first["reason"] and first["evidence"]
    assert len(set(item["rank"] for item in page["items"])) == 20
    assert not set(first) & {"body", "actor", "username", "password", "record", "note"}
    one = client.get(path, headers=headers, params={**params, "page": 2, "page_size": 1}).json()
    assert one["items"] == [page["items"][1]]
    filtered = client.get(
        path,
        headers=headers,
        params={**params, "month": first["month"], "maker": first["maker"], "q": first["vehicle"]},
    ).json()
    assert first in filtered["items"]
    assert all(
        row["month"] == first["month"] and row["maker"] == first["maker"]
        for row in filtered["items"]
    )
    data = summary["coverage"]["monthly"][0]
    month = client.get(path, headers=headers, params={**params, "month": data["month"]}).json()
    assert month["total"] == data["unclassified_rows"]
    market.publish_extended(market.RAW_SALES.head(6).copy(), 0, None)
    assert client.get(path, headers=headers, params=params).status_code == 409


def test_quality_issue_missing_union_and_normalized_rank_groups(client, register_login):
    _, admin = register_login(admin=True)
    frame = market.RAW_SALES.head(3).copy()
    frame["vehicle"] = ["Model Y", "model y", "Model Y"]
    frame["maker"] = ["甲", "甲", "乙"]
    frame["vehicle_id"] = [None, "411", "821"]
    frame["price_range"] = ["  ", "3", "4"]
    frame["rank"] = [None, 2, 3]
    frame["energy_type"] = ["未匹配", "未匹配", "未匹配"]
    market.publish_extended(frame, 0, None)
    summary = client.get("/api/data-quality", headers=EXTENDED).json()
    assert summary["multi_rank_groups"] == 1
    assert summary["coverage"]["reasons"] == [
        {"code": "unspecified", "label": "原因未细分", "rows": 3}
    ]
    assert summary["field_quality"]["missing_rows"] == 1
    for kind in ("missing", "multi_rank"):
        response = client.get(
            "/api/data-quality/issues",
            headers={**EXTENDED, **admin},
            params={"kind": kind, "version_digest": summary["provenance"]["version_digest"]},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        (row,) = data["items"]
        if kind == "missing":
            assert row["missing_fields"] == ["rank", "price_range"] and row["rank"] is None
        else:
            assert {r["vehicle_id"] for r in row["members"]} == {None, "411"}


def test_live_validation_does_not_change_published_inputs(client):
    before = client.get("/api/data-quality", headers=EXTENDED).json()
    with db_conn() as conn:
        conn.execute("INSERT INTO ah_pages(sid,status,issue) VALUES('quality','异常隔离',1)")
        conn.execute("INSERT INTO ev_runs(kind,state) VALUES('next','失败')")
    after = client.get("/api/data-quality", headers=EXTENDED).json()
    for key in ("coverage", "field_quality", "provenance", "history", "ingestion"):
        assert before[key] == after[key]
    assert after["last_update_failed"] is True
    assert (
        after["live_validation"]["issue_spec_count"]
        == before["live_validation"]["issue_spec_count"] + 1
    )


def test_vehicle_lists_preserve_distinct_codes_and_ambiguous_missing_code(client):
    frame = market.RAW_SALES.head(3).copy()
    frame["vehicle"] = "同名车"
    frame["maker"] = "甲"
    frame["vehicle_id"] = ["123.0", "456", None]
    frame["energy_type"] = "纯电动"
    frame["sales"] = [50, 36, 20]
    market.publish_extended(frame, 0, None)
    for url, field in [("/api/vehicles", "total_sales"), ("/api/top", "sales")]:
        result = client.get(url, headers=EXTENDED).json()
        assert [(r["vehicle_id"], r[field]) for r in result["items"]] == [
            ("123", 50),
            ("456", 36),
            (None, 20),
        ]
        assert all(r["ambiguous"] for r in result["items"])

    market.publish_extended(frame.iloc[[0, 2]], 0, None)
    items = client.get("/api/vehicles", headers=EXTENDED).json()["items"]
    assert len(items) == 2 and all(item["ambiguous"] for item in items)
    assert items[1]["vehicle_id"] is None
    frame["month"] = market.RAW_SALES.month.drop_duplicates().head(3).to_list()
    market.publish_extended(frame.iloc[[0, 2]], 0, None)
    (item,) = client.get("/api/vehicles", headers=EXTENDED).json()["items"]
    assert item["vehicle_id"] is None and item["total_sales"] == 70
    assert item["ambiguous"] is False


def test_coverage_snapshot_precision_and_explicit_zero(client):
    frame = market.RAW_SALES.head(5000).copy()
    frame["price_range"] = "1"
    frame.at[frame.index[0], "price_range"] = "  "
    frame["energy_type"] = "未匹配"
    market.publish_extended(frame, 0, None)
    data = client.get("/api/data-quality", headers=EXTENDED).json()
    assert data["field_quality"]["completeness_rate"] == 100
    assert (
        data["field_quality"]["missing_rows"] == 1 and data["field_quality"]["missing_cells"] == 1
    )
    assert data["field_quality"]["nonempty_cells"] == 29999
    assert data["coverage"]["match_rate"] == 0
    assert data["coverage"]["unclassified_rows"] == len(frame)


def test_issue_access_follows_analyst_role(client, register_login):
    _, admin = register_login(admin=True)
    other, viewer = register_login()
    path = "/api/data-quality/issues"
    digest = _source(client, {})["version_digest"]
    access = {"version_digest": digest, "kind": "unclassified"}
    assert client.get(path, headers=viewer, params=access).status_code == 403
    change = client.patch(
        f"/api/admin/users/{other['id']}", headers=admin, json={"role": "analyst"}
    )
    assert change.status_code == 200
    cases = client.get(path, headers=viewer, params=access).json()
    assert cases["total"] == 22960 and len(cases["items"]) == 20
    assert cases["version_digest"] == digest and cases["version_key"] == "baseline"
    assert all(row["reason_code"] in {"multiple", "no_evidence", "early"} for row in cases["items"])
    assert client.get(path, headers={**viewer, **EXTENDED}, params=access).status_code == 409


def test_business_titles_and_custom_spec_source(client, monkeypatch, tmp_path):
    for key, title in (("baseline", "基准数据集"), ("extended", "最新发布版本")):
        headers = {"X-NEV-Version": key}
        overview = client.get("/api/overview", headers=headers).json()
        quality = client.get("/api/data-quality", headers=headers).json()
        assert quality["provenance"]["data_label"] == overview["version"] == title
        assert quality["specs_origin"] == "汽车之家配置资料"
        assert quality["provenance"]["version_digest"] == overview["version_digest"]
    from backend.services import market_service

    monkeypatch.setattr(market_service, "SPECS_PATH", tmp_path / "import.csv")
    assert (
        client.get("/api/data-quality", headers=EXTENDED).json()["specs_origin"] == "导入的配置资料"
    )
