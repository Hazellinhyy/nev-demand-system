from math import isclose

import pytest


def test_market_context_requires_role_snapshot_and_supported_period(client, register_login):
    params = dict(vehicle="Model Y", energy_type="新能源汽车", horizon=3, version_digest="0" * 64)
    path = "/api/forecast/context"
    _, viewer = register_login()
    _, admin = register_login(admin=True)
    assert client.get(path, params=params).status_code == 401
    assert client.get(path, params=params, headers=viewer).status_code == 403
    assert client.get(path, params=params, headers=admin).status_code == 409
    for invalid in ({"horizon": 2}, {"version_digest": "broken"}, {"vehicle": ""}):
        assert client.get(path, params=params | invalid, headers=admin).status_code == 422


@pytest.mark.parametrize("version", ["baseline", "extended"])
def test_context_scores_from_same_actual_months(client, register_login, version):
    _, admin = register_login(admin=True)
    headers = admin | {"X-NEV-Version": version}
    params = dict(vehicle="Model Y", energy_type="新能源汽车")
    history = client.get("/api/forecast/history", headers=headers, params=params).json()
    digest = history["version_digest"]
    result = client.get(
        "/api/forecast/context",
        headers=headers,
        params=params | dict(horizon=3, version_digest=digest),
    )
    assert result.status_code == 200, result.text[:300]
    data = result.json()
    assert data["version_digest"] == digest and data["version_key"] == version
    reports = data["charging_at_origin"]
    assert reports[data["as_of"]]["month"] == ("2026-04" if version == "baseline" else "2026-09")
    assert set(reports) == {data["as_of"], *(w["train_end"] for w in data["windows"])}
    assert all(row is None or row["published"][:7] <= origin for origin, row in reports.items())
    assert data["inputs"]["sales"] == history["history_values"]
    assert data["inputs"]["months"] == history["history_labels"]
    assert data["available"] and data["points"] == 3 * data["folds"] and data["folds"] >= 2
    assert not data["price_used"] and not data["price_folds"]
    assert data["forecast_labels"][0] == ("2026-06" if version == "baseline" else "2026-11")
    actual = dict(zip(history["history_labels"], history["history_values"], strict=True))
    assert [m for fold in data["windows"] for m in fold["months"]] == history["history_labels"][
        -data["points"] :
    ]
    assert {"average", "seasonal", "sales", "calendar", "market"} <= {
        m["key"] for m in data["methods"]
    }
    for method in data["methods"]:
        assert len(method["forecast"]) == 3
        diffs = []
        for fold in data["windows"]:
            assert fold["train_end"] < min(fold["months"])
            assert fold["actual"] == [actual[month] for month in fold["months"]]
            diffs.extend(
                abs(y - p)
                for y, p in zip(fold["actual"], fold["predictions"][method["key"]], strict=True)
            )
        assert isclose(method["mae"], sum(diffs) / len(diffs), abs_tol=0.001)
    if version == "extended":
        short = client.get(
            "/api/forecast/context",
            headers=headers,
            params=params | dict(vehicle="星愿", horizon=12, version_digest=digest),
        ).json()
        assert not short["available"] and not short["methods"] and short["reason"]
