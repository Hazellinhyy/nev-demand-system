"""离线读取随附市场快照，通过实际端点核验外部因素的可见时间和共同样本。"""

import json
import math
import shutil

import pytest

from backend.services import factor_sources

pytestmark = pytest.mark.usefixtures("no_external_network")


@pytest.fixture
def context(client, register_login):
    _, admin = register_login(admin=True)
    versions = client.get("/api/versions").json()

    def load(version="extended", energy="新能源汽车", horizon=3):
        response = client.get(
            "/api/forecast/context",
            headers={**admin, "X-NEV-Version": version},
            params={
                "vehicle": "Model Y",
                "energy_type": energy,
                "horizon": horizon,
                "version_digest": versions[version + "_digest"],
            },
        )
        assert response.status_code == 200, response.text[:300]
        return response.json()

    return load


def test_cutoff_excludes_later_sources_and_matches_publications(context):
    data = context()
    factors = data["factors"]
    assert data["as_of"] == "2026-10" and not factors["issues"]
    observations = factors["at_origin"]["2026-10"]
    assert {row["month"] for row in observations.values()} == {"2026-09"}
    charging = observations["charging"]
    report = data["charging_at_origin"]["2026-10"]
    assert charging["url"] == report["url"] and charging["url"].startswith(
        "https://www.nea.gov.cn/"
    )
    assert charging["available"] == report["published"] == "2026-10-22"
    assert charging["value"] == round(100 * (520.7 / 516.0 - 1), 6)
    assert observations["price"]["value"] == -0.2
    assert observations["price"]["available"] == "2026-10-14"
    assert observations["attention"]["value"] == 83.2
    assert observations["attention"]["available"] == "2026-10-09"
    earlier = context(version="baseline")
    assert earlier["factors"]["digest"] != factors["digest"]
    for study in (earlier, data):
        evidence = study["factors"]
        assert all(e["published"][:7] <= study["as_of"] for e in evidence["events"])
        for series in evidence["series"].values():
            assert series and all(row["available"][:7] <= study["as_of"] for row in series)
        for origin, items in evidence["at_origin"].items():
            for key, row in items.items():
                if row:
                    assert row["month"] < row["available"][:7] <= origin
                    assert row in evidence["series"][key]


def _metrics(records, key):
    errors = [abs(p - y) for r in records for p, y in zip(r[key], r["actual"], strict=True)]
    total = sum(sum(r["actual"]) for r in records)
    return {
        "mae": round(sum(errors) / len(errors), 3),
        "rmse": round(math.sqrt(sum(e**2 for e in errors) / len(errors)), 3),
        "wape": round(100 * sum(errors) / total, 3),
    }


def test_scores_use_exact_joint_windows_and_original_baselines(context):
    data = context()
    original = {w["train_end"]: w for w in data["windows"]}
    groups = {row["key"]: row for row in data["factors"]["results"]}
    assert set(groups) == {"policy", "price", "attention", "charging", "combined"}
    common = {w["origin"] for w in groups["combined"]["windows"] if w["prediction"]}
    assert 2 <= len(common) < groups["price"]["folds"]
    for result in groups.values():
        paired = [w for w in result["windows"] if w["prediction"]]
        shared = [w for w in paired if w["origin"] in common]
        assert len(paired) == result["folds"] and result["points"] == len(paired) * data["horizon"]
        assert {row["origin"] for row in shared} == common
        for row in paired:
            source = original[row["origin"]]
            assert row["months"] == source["months"] and row["actual"] == source["actual"]
            assert row["baseline"] == source["predictions"]["market"]
            assert row["average"] == source["predictions"]["average"]
        for score, rows in ((result["common_score"], shared), (result["score"], paired)):
            assert score["baseline"] == _metrics(rows, "baseline")
            assert score["average"] == _metrics(rows, "average")
            assert score["augmented"] == _metrics(rows, "prediction")


def test_insufficient_common_windows_do_not_replace_unavailable_scores(context):
    groups = {r["key"]: r for r in context(horizon=6)["factors"]["results"]}
    assert groups["combined"]["folds"] < 2
    assert groups["price"]["score"] is not None
    assert all(r["common_score"] is None for r in groups.values())


@pytest.mark.parametrize(
    "filename, key", [("auto_ppi.json", "price"), ("consumption_index.json", "attention")]
)
def test_corrupt_file_only_disables_affected_group_and_joint_model(
    context, tmp_path, monkeypatch, filename, key
):
    intact = context()
    directory = tmp_path / "industry"
    shutil.copytree(factor_sources._DIRECTORY, directory)
    (directory / filename).write_text("[", encoding="utf-8")
    monkeypatch.setattr(factor_sources, "_DIRECTORY", directory)
    damaged = context()
    assert damaged["windows"] == intact["windows"]
    before = {row["key"]: row for row in intact["factors"]["results"]}
    factors = damaged["factors"]
    assert factors["digest"] != intact["factors"]["digest"]
    assert set(factors["issues"]) == {key} and factors["series"][key] == []
    for result in factors["results"]:
        name = result["key"]
        assert result["common_score"] is None
        if name in (key, "combined"):
            assert result["folds"] == 0 and result["score"] is None
            assert result["current"]["reason"] and not result["current"]["prediction"]
        else:
            assert result["windows"] == before[name]["windows"]
            assert result["score"] == before[name]["score"]


def test_all_energy_scope_retains_original_study_only(context):
    data = context(energy="全部能源类型")
    assert data["available"] and data["windows"]
    assert "新能源" in data["factors"]["reason"]
    assert data["factors"]["results"] == []
    assert data["factors"]["cohort"] is None


def test_published_cohort_matches_version_scope_horizon_and_common_origins(context):
    data = context()
    factors = data["factors"]
    cohort = factors["cohort"]
    assert cohort["vehicles"] == 92 and cohort["points"] == 552
    assert sorted(cohort["origins"]) == ["2026-04", "2026-07"]
    assert cohort["points"] == cohort["vehicles"] * len(cohort["origins"]) * data["horizon"]
    assert cohort["baseline"] == 52.734 and cohort["average"] == 33.191
    rows = {row["key"]: row for row in cohort["rows"]}
    assert set(rows) == {r["key"] for r in factors["results"]}
    assert rows["combined"]["wape"] == 46.823 and rows["combined"]["wins"] == 52
    assert context(version="baseline")["factors"]["cohort"] is None
    assert context(energy="纯电动")["factors"]["cohort"] is None
    assert context(horizon=6)["factors"]["cohort"] is None


def test_valid_price_revision_disables_frozen_cohort_but_keeps_live_study(
    context, tmp_path, monkeypatch
):
    original = context()
    assert original["factors"]["cohort"] is not None
    directory = tmp_path / "industry"
    shutil.copytree(factor_sources._DIRECTORY, directory)
    monkeypatch.setattr(factor_sources, "_DIRECTORY", directory)
    # 先核对原样复制时仍有对照，排除仅因迁移了档案路径而失效的假阳性。
    assert context()["factors"]["cohort"] == original["factors"]["cohort"]
    path = directory / "auto_ppi.json"
    series = json.loads(path.read_text(encoding="utf-8"))
    next(row for row in series if row["month"] == "2026-09")["value"] = 0.5
    path.write_text(json.dumps(series, ensure_ascii=False), encoding="utf-8")
    revised = context()
    assert revised["version_digest"] == original["version_digest"]
    assert revised["windows"] == original["windows"]
    factors = revised["factors"]
    assert not factors["issues"] and factors["at_origin"]["2026-10"]["price"]["value"] == 0.5
    assert factors["digest"] != original["factors"]["digest"]
    assert factors["cohort"] is None
    scores = {row["key"]: row["common_score"] for row in factors["results"]}
    assert scores["combined"] and scores["price"]
