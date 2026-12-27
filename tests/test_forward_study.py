"""后到榜单评分不得重训或覆盖预测。使用已发布月份检查拒收和证据回放。"""

import json
from pathlib import Path

import pandas as pd
import pytest

from backend.collection.sales_package import pack_snapshot
from backend.repositories.experiment_repository import snapshot_digest
from backend.verification.audit import BUNDLE, load_json, verify_snapshot
from scripts.audit import forward_study as forward
from scripts.audit import recommendation_study as old
from scripts.audit import rolling_study as study

SAMPLES: Path = forward.ARCHIVE.parent


def test_real_captures_match_archive_and_empty_is_not_zero():
    october = load_json(SAMPLES / "2026-10实采复查.json")
    assert october["rows"] == load_json(BUNDLE / "2026-10.json")["rows"]
    outcome = verify_snapshot(october, "2026-10")
    assert outcome["status"] == "verified" and outcome["page_count"] == 32
    assert outcome["row_count"] == 629 and outcome["sales"] == 1647263
    november = load_json(SAMPLES / "2026-11空榜复查.json")
    result = verify_snapshot(november, "2026-11")
    assert result["status"] == "unpublished" and result["sales"] is None
    with pytest.raises(ValueError):
        pack_snapshot(november)


def test_future_has_no_outcomes_and_matches_all_training_rows(isolated_local_db):
    assert forward.verify()["eligible"] == 188
    doc = forward.archive()
    assert doc["months"] == ["2026-11", "2026-12", "2027-01"]
    assert sum(not r["failures"] for r in doc["records"]) == 187
    assert all(r["origin"] == "2026-10" for r in doc["records"])
    result = forward.score_packages([])
    assert result["summary"] is None and result["pending"] == doc["months"]
    assert "records" not in result


def test_non_target_repeated_or_changed_files_are_rejected(tmp_path, monkeypatch):
    path = tmp_path / "oct.nev-sales.json"
    path.write_bytes(pack_snapshot(load_json(SAMPLES / "2026-10实采复查.json")))
    with pytest.raises(ValueError, match="目标月"):
        forward.score_packages([path])
    with pytest.raises(FileExistsError):
        forward.write_new(path, {})
    with monkeypatch.context() as changed:
        changed.setattr(forward, "ARCHIVE", path)
        with pytest.raises(ValueError, match="摘要"):
            forward.score_packages([])
    # 仅测试历史月份的包接收与校验，不能作为未来检验的观测。
    monkeypatch.setattr(forward, "archive", lambda: {})
    monkeypatch.setattr(forward, "MONTHS", ["2026-10", "2026-11", "2026-12"])
    assert forward.score_packages([path])["pending"] == ["2026-11", "2026-12"]
    with pytest.raises(ValueError, match="目标月"):
        forward.score_packages([path, path])


def test_known_months_are_distinct_and_reproducible():
    report = json.loads((SAMPLES / "原样本五种方法回放.json").read_bytes())
    meta, rejected, cohort = old.cohort()
    assert (
        report["rejected"] == rejected
        and report["version"]["base_file_digest"] == meta["base_file_digest"]
    )
    assert study.targets(study.ORIGINS[-1])[-1] < min(report["months"])
    sources, lookup = old.observed()
    assert sources == report["sources"]
    forecasts = []
    for row, record in zip(cohort, report["records"], strict=True):
        assert snapshot_digest({**row, "origin": old.CUTOFF}) == record["input_digest"]
        forecasts.append({k: v for k, v in record.items() if k not in ("actual", "status")})
    assert report["frozen_digest"] == snapshot_digest(
        dict(
            version=report["version"],
            rejected=rejected,
            libraries=report["libraries"],
            records=forecasts,
        )
    )
    frame = pd.DataFrame.from_records(
        [
            (pd.Timestamp(m + "-01"), model, maker, sales)
            for (m, model, maker), values in lookup.items()
            for sales in values
        ],
        columns=["month", "vehicle", "maker", "sales"],
    )
    rows = study.score(frame, forecasts)
    assert rows == report["records"] and study.summarize(rows) == report["summary"]
    assert report["summary"]["paired"] == 158
    assert report["summary"]["scores"]["legacy"]["mae"] == 1183.274
