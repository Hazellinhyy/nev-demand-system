"""车群模型的季节样本、固定档案和离线后验评分。"""

from statistics import mean, median

import numpy as np
import pytest

from backend.collection.sales_package import pack_snapshot
from backend.domain.forecasting import peer
from backend.services import recommendation_study as archives
from backend.verification.audit import BUNDLE, load_json, verify_snapshot
from scripts.audit import forward_study as forward
from scripts.audit import peer_study as study
from scripts.audit import rolling_study as rolling


def test_rebuild_offline_and_check_factors_independently(isolated_local_db, no_external_network):
    result = study.verify()
    summary = result["historical"]["summary"]
    assert summary["paired"] == 1122 and summary["points"] == 3366
    assert summary["wins"] + summary["losses"] + summary["ties"] == 1122
    assert len(result["pending"]["records"]) == 188
    assert all("actual" not in r and "status" not in r for r in result["pending"]["records"])
    _, frame = rolling.base()
    origin = rolling.ORIGINS[0]
    past = frame.loc[frame.month <= origin + "-01"].sample(frac=1, random_state=42)
    fit = study.calibrate(past, origin)
    assert fit == result["historical"]["windows"][0]["calibration"]
    rows, _ = rolling.sample(frame, origin)
    sales = [r["values"] for r in rows if sum(r["values"][-15:-12]) > 0]
    expected = [
        0.5 + 0.5 * median(min(2, v[i] / mean(v[-15:-12])) for v in sales) for i in (-12, -11, -10)
    ]
    assert fit["peers"] == len(sales)
    assert fit["factors"] == pytest.approx(expected)
    with pytest.raises(ValueError, match="少于 10"):
        peer.factors(np.array([v[-15:-9] for v in sales[:9]]))
    with pytest.raises(ValueError, match="无效销量"):
        peer.factors(np.zeros((10, 6)))


def test_no_scores_before_complete_verified_months(no_external_network):
    pending = study.score_packages([])
    assert pending["summary"] is None and pending["pending"] == forward.MONTHS
    assert "records" not in pending and pending["peer_archive_sha256"] == archives.PEER_SHA256
    november = load_json(forward.ARCHIVE.parent / "2026-11空榜二次复查.json")
    check = verify_snapshot(november, "2026-11")
    assert check["status"] == "unpublished" and check["sales"] is None
    with pytest.raises(ValueError):
        pack_snapshot(november)


def test_offline_scoring_on_known_months_only(tmp_path, monkeypatch, no_external_network):
    """改用五月起点和六月至八月原始证据检验评分流程。不得作为十月前瞻成绩。"""
    original = load_json(forward.ARCHIVE.parent / "原样本五种方法回放.json")
    report = load_json(archives.PEER_STUDY)
    months = original["months"]
    _, frame = rolling.base()
    _, predictions = study.predict_at(frame, "2026-05", original["records"])
    monkeypatch.setattr(forward, "archive", lambda: original)
    monkeypatch.setattr(forward, "MONTHS", months)
    monkeypatch.setattr(study, "calibrate", lambda *_: pytest.fail("评分不能重算车群"))
    paths = []
    for month in months:
        path = tmp_path / (month + ".nev-sales.json")
        path.write_bytes(pack_snapshot(load_json(BUNDLE / (month + ".json"))))
        paths.append(path)
    assert forward.score_packages(paths[:2])["summary"] is None
    # 八月原榜第 600 与 601 名重复，按新月包规则须拒绝，不能用旧修订规则放行。
    with pytest.raises(ValueError, match="跨页重复"):
        forward.score_packages(paths)
    # 单独用已经核验、保留历史修订的旧实验实绩验证汇总逻辑。
    scores = study.merge_scores(original["records"], predictions)
    assert scores["summary"] == report["additional"]["summary"]
    assert len(scores["records"]) == scores["eligible"] == 176
    assert scores["missing"] + scores["failed"] == 18
    predictions.reverse()
    with pytest.raises(ValueError, match="车系或训练输入"):
        study.merge_scores(original["records"], predictions)
