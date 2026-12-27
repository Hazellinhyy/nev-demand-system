"""九期配对、手工基线与归档权限。直接从基准数据提取完整训练样本。"""

import json

import numpy as np
import pytest

from backend.domain.forecasting import _predict_named
from backend.domain.forecasting.registry import WEIGHTED
from backend.services import recommendation_study as archive
from backend.services.model_recommendation import stable_choice
from scripts.audit import rolling_study as study
from scripts.audit.recommendation_checks import development

URL = "/api/forecast/recommendation/windows"


def test_windows_access_and_digest(client, register_login, monkeypatch, tmp_path):
    _, admin = register_login(admin=True)
    _, viewer = register_login()
    assert client.get(URL).status_code == 401
    assert client.get(URL, headers=viewer).status_code == 403
    res = client.get(URL, headers=admin)
    assert res.status_code == 200 and res.content == archive.ROLLING_STUDY.read_bytes()
    assert "no-store" in res.headers["cache-control"]
    monkeypatch.setattr(archive, "ROLLING_STUDY", tmp_path / "rolling.json")
    assert client.get(URL, headers=admin).status_code == 503
    archive.ROLLING_STUDY.write_bytes(res.content + b" ")
    assert client.get(URL, headers=admin).status_code == 409


def test_reconstruct_rolling_pairs_and_predictions():
    result = study.verify()
    assert result["eligible"] == result["paired"] + result["failed"] + result["missing"] == 1220
    assert result["points"] == 3366 and result["vehicles"] == 246
    doc = json.loads(archive.read_rolling_study())
    months = [m for w in doc["windows"] for m in w["months"]]
    assert len(set(months)) == len(months) == 27
    assert months[0] == "2024-03" and months[-1] == "2026-05"
    _, frame = study.base()
    groups, _ = study.tasks(frame)
    actual = []
    predictions = {key: [] for key in study.METHODS}
    for r in doc["records"]:
        train = next(row for row in groups[r["vehicle"]] if row["origin"] == r["origin"])
        assert max(train["months"]) == r["origin"] < min(study.targets(r["origin"]))
        x = train["values"]
        level = (x[-3] + 2 * x[-2] + 3 * x[-1]) / 6
        base = sum(x[-15:-12]) / 3
        weighted = [level * (0.67 + 0.33 * min(2, v / base)) if base else level for v in x[-12:-9]]
        p = r["predictions"]
        assert p["weighted"] == pytest.approx(weighted)
        assert p["average"] == pytest.approx([sum(x[-3:]) / 3] * 3)
        if r["status"] == "paired":
            actual.extend(r["actual"])
            for key in study.METHODS:
                predictions[key].extend(p[key])
    for key, values in predictions.items():
        errors = [abs(a - b) for a, b in zip(actual, values, strict=True)]
        assert result["scores"][key]["mae"] == round(sum(errors) / len(errors), 3)
        assert result["scores"][key]["wape"] == round(sum(errors) / sum(actual) * 100, 3)


def test_development_period_stops_before_scored_months():
    trial = development()
    assert isinstance(trial["origins"], list) and trial["origins"]
    assert study.targets(trial["origins"][-1])[-1] == study.ORIGINS[0]
    assert trial["paired"] == 360
    scores = trial["scores"]
    assert isinstance(scores, dict)
    assert scores["adjusted"]["mae"] == 1923.128


def test_weighted_zero_short_and_extreme_history():
    for x in [[3, 6, 9], [0] * 12 + [3, 6, 9]]:
        assert list(_predict_named(np.array(x), 3, WEIGHTED)) == [7] * 3
    x = np.array([1, 1, 1, 0, 1, 999] + [0] * 6 + [3, 6, 9])
    assert _predict_named(x, 3, WEIGHTED) == pytest.approx([7 * 0.67, 7, 7 * 1.33])


@pytest.mark.parametrize(
    "errors,chosen", [([9, 9, 9], "移动平均"), ([2, 2, 10], WEIGHTED), ([9.1] * 3, WEIGHTED)]
)
def test_choice_requires_all_folds_and_sufficient_gain(errors, chosen):
    def row(name, values):
        return dict(
            algorithm=name,
            status="成功",
            mae=np.mean(values),
            points=[dict(error=-e) for e in values],
        )

    best = row("移动平均", errors)
    anchor = row(WEIGHTED, [10] * 3)
    assert stable_choice([best, anchor], best, "mae", 3)[0] == chosen
    assert stable_choice([best], best, "mae", 3)[0] == "移动平均"
