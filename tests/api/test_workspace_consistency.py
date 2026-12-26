"""隔离库重现并行修改、过期权限和同月换版。"""

import pytest
from fastapi import HTTPException

from backend.core.database import db_conn
from backend.repositories.task_repository import get_scheduler_config
from backend.services import market_service as market
from backend.services import scheduler_service

SCHEDULE = "/api/update-center/schedule"
SUMMARY = "/api/update-center/summary"


def test_parallel_schedule_edits_require_review(client, register_login):
    _, admin = register_login(admin=True)
    old = client.get(SUMMARY, headers=admin).json()["config"]["schedule_version"]
    plan = dict(enabled=False, hours=72, update_mode="offline", schedule_version=old)
    assert client.patch(SCHEDULE, headers=admin, json=plan).status_code == 200
    stale = client.patch(SCHEDULE, headers=admin, json={**plan, "hours": 96})
    assert stale.status_code == 409 and "计划" in stale.json()["detail"]
    with db_conn() as conn:
        current = get_scheduler_config(conn)
        assert (current["schedule_version"], current["hours"], current["update_mode"]) == (
            old + 1,
            72,
            "offline",
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM audit_logs WHERE action='update_center.schedule'"
            ).fetchone()[0]
            == 1
        )
    for bad in [None, -1, True, str(old)]:
        rejected = client.patch(SCHEDULE, headers=admin, json={**plan, "schedule_version": bad})
        assert rejected.status_code == 400
    reviewed = client.patch(
        SCHEDULE, headers=admin, json={**plan, "hours": 96, "schedule_version": old + 1}
    )
    assert reviewed.status_code == 200 and reviewed.json()["schedule_version"] == old + 2


def test_schedule_rechecks_access_after_obtaining_lock(register_login):
    user, _ = register_login(admin=True)
    with db_conn() as conn:
        old = get_scheduler_config(conn)
        conn.execute("UPDATE users SET role='viewer' WHERE id=?", (user["id"],))
    with pytest.raises(HTTPException) as exc:
        scheduler_service.update_schedule(dict(enabled=True, hours=48), user)
    assert exc.value.status_code == 403
    with db_conn() as conn:
        assert get_scheduler_config(conn) == old


def test_same_month_publication_and_filters_use_snapshot_digests(client, monkeypatch):
    before = client.get("/api/versions").json()
    snapshot = market.EXTENDED
    changed = snapshot.sales.copy()
    changed.loc[changed.index[-1], "sales"] += 1
    amended = market._snapshot(
        changed,
        "extended",
        snapshot.approved_specs,
        snapshot.spec_digest,
        snapshot.published_snapshots,
    )
    monkeypatch.setattr(market, "EXTENDED", amended)
    after = client.get("/api/versions").json()
    assert (
        before["extended"] == after["extended"]
        and before["spec_revision"] == after["spec_revision"]
    )
    assert before["extended_digest"] != after["extended_digest"] == amended.version_digest
    assert before["baseline_digest"] == after["baseline_digest"]
    for key in ("extended", "baseline"):
        filters = client.get("/api/filters", headers={"X-NEV-Version": key}).json()
        assert filters["version_key"] == key
        assert filters["version_digest"] == after[key + "_digest"]


def test_session_and_export_responses_are_not_cacheable(client, register_login):
    _, admin = register_login(admin=True)
    for response in [
        client.get("/api/auth/me", headers=admin),
        client.get("/api/auth/me"),
        client.get("/api/update-center/history.csv", headers=admin),
        client.get("/api/versions"),
    ]:
        assert "no-store" in response.headers.get("cache-control", "")
        assert response.headers["X-Request-ID"]


def test_revoked_permissions_during_report_generation_and_publication(
    client, register_login, monkeypatch
):
    from backend.services import experiment_service as reports

    actor, headers = register_login(admin=True)
    data = dict(
        vehicle="Model Y",
        energy_type="新能源汽车",
        algorithm="季节性朴素",
        horizon=3,
        expected_digest=market.current_snapshot().version_digest,
    )
    endpoint = "/api/forecast/reports"
    rid = client.post(endpoint, headers=headers, json=data).json()["id"]
    calculate = reports.get_forecast

    def revoke_after_forecast(**params):
        result = calculate(**params)
        with db_conn() as conn:
            conn.execute("UPDATE users SET role='viewer' WHERE id=?", (actor["id"],))
        return result

    monkeypatch.setattr(reports, "get_forecast", revoke_after_forecast)
    response = client.post(endpoint, headers=headers, json=data)
    assert response.status_code == 403
    with pytest.raises(HTTPException) as denied:
        reports.set_experiment_run_publish_state(rid, {"published": True}, actor)
    assert denied.value.status_code == 403
    with db_conn() as conn:
        assert [tuple(row) for row in conn.execute("SELECT id,status FROM forecast_runs")] == [
            (rid, "private")
        ]
        assert (
            conn.execute(
                "SELECT count(*) FROM audit_logs WHERE action LIKE 'experiment.%'"
            ).fetchone()[0]
            == 1
        )
