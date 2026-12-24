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
