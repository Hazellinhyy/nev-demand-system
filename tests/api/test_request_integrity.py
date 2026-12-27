"""验证版本、输入边界和写事务中的会话有效性，仅使用隔离库。"""

from datetime import datetime, timedelta, timezone

import pytest

from backend.core.database import db_conn
from backend.core.security import token_digest
from backend.services import experiment_service, research_assets


def test_version_header_is_unambiguous_and_never_falls_back_silently(client):
    url = "/api/market/overview"
    default = client.get(url)
    assert default.status_code == 200 and default.json()["meta"]["version_key"] == "baseline"
    for values in (["typo"], [""], ["extended", "baseline"], ["extended", "extended"]):
        response = client.get(url, headers=[("X-NEV-Version", v) for v in values])
        assert response.status_code == 400
        assert "版本" in response.json()["detail"]
        assert response.headers["cache-control"] == "private, no-store"
        assert len(response.headers["x-request-id"]) == 32
    later = client.get(url, headers={"X-NEV-Version": "extended"})
    assert later.json()["meta"]["version_key"] == "extended"


def test_out_of_range_ids_do_not_reach_sqlite(client, register_login):
    _, headers = register_login(admin=True)
    for key in (str(2**63), "-1", "0"):
        for route in (
            "datasets/{}",
            "forecast-runs/{}",
            "forecast-runs/{}/outcomes",
            "forecast-runs/{}/report.pdf",
            "forecast-runs/{}/report.md",
            "forecast-runs/{}/export.xlsx",
            "update-center/autohome/pages/{}",
            "update-center/tasks/{}",
            "update-center/snapshots/{}",
            "update-center/snapshots/{}/verify",
            "research/overview?release_id={}",
        ):
            response = client.get("/api/" + route.format(key), headers=headers)
            assert response.status_code == 422, (route, response.status_code)
    # 历史核验为文件清单下标，保留原有的 0 和 -1。
    for idx in (0, -1):
        assert client.get(f"/api/update-center/history/file/{idx}", headers=headers).is_success


def test_invalid_payload_does_not_echo_request_or_break_json(client, register_login):
    _, headers = register_login(admin=True)
    response = client.post(
        "/api/research/rolling",
        headers={**headers, "Content-Type": "application/json"},
        content=b'{"gate":1e800,"book":"private-string"}',
    )
    assert response.status_code == 422
    assert "private-string" not in response.text
    assert {tuple(item["loc"]) for item in response.json()["detail"]} == {
        ("body", "gate"),
        ("body", "book"),
    }


@pytest.mark.parametrize("reason", ["logout", "password", "expiry", "role_cycle"])
def test_report_cannot_commit_if_its_session_changed(client, register_login, monkeypatch, reason):
    actor, headers = register_login(admin=True)
    original = experiment_service.get_forecast

    def calculate(*args, **kwargs):
        result = original(*args, **kwargs)
        if reason == "logout":
            assert client.post("/api/auth/logout", headers=headers).is_success
        elif reason == "password":
            changed = client.post(
                "/api/auth/change-password",
                headers=headers,
                json={"current_password": "TestPass123", "new_password": "FreshPass123"},
            )
            assert changed.is_success
        else:
            with db_conn() as db:
                if reason == "expiry":
                    db.execute(
                        "UPDATE sessions SET expires_at=? WHERE user_id=?",
                        (
                            (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
                            actor["id"],
                        ),
                    )
                else:
                    for role in ("viewer", "admin"):
                        db.execute(
                            "UPDATE users SET role=?,version=version+1 WHERE id=?",
                            (role, actor["id"]),
                        )
        return result

    monkeypatch.setattr(experiment_service, "get_forecast", calculate)
    metadata = client.get("/api/versions").json()
    response = client.post(
        "/api/forecast/reports",
        headers={**headers, "X-NEV-Version": "extended"},
        json={
            "vehicle": "Model Y",
            "algorithm": "移动平均",
            "horizon": 3,
            "energy_type": "新能源汽车",
            "expected_digest": metadata["extended_digest"],
        },
    )
    assert response.status_code == (403 if reason == "role_cycle" else 401)
    with db_conn() as db:
        assert not db.execute("SELECT 1 FROM forecast_runs").fetchone()
        assert not db.execute(
            "SELECT 1 FROM audit_logs WHERE target_type='forecast_run'"
        ).fetchone()


def test_release_checks_session_before_committing_after_long_validation(
    client, register_login, monkeypatch
):
    _, headers = register_login(admin=True)
    original = research_assets.validate_entries

    def complete(*args):
        original(*args)
        assert client.post("/api/auth/logout", headers=headers).is_success

    monkeypatch.setattr(research_assets, "validate_entries", complete)
    response = client.post("/api/research/sync", headers=headers)
    assert response.status_code == 401
    with db_conn() as db:
        assert not db.execute("SELECT 1 FROM research_releases").fetchone()
        assert not db.execute("SELECT 1 FROM audit_logs WHERE action='research.sync'").fetchone()
        failed = db.execute("SELECT state,finished FROM ev_runs WHERE kind='research'").fetchone()
        assert failed["state"] == "失败" and failed["finished"]


def test_login_retires_expired_sessions_without_disclosing_session_fields(client, register_login):
    actor, first = register_login(admin=True)
    with db_conn() as db:
        db.execute("UPDATE sessions SET expires_at=?", (datetime.now(timezone.utc).isoformat(),))
    login = {"username": actor["username"], "password": "TestPass123"}
    auth = client.post("/api/auth/login", json=login).json()
    assert auth["user"] == actor
    who = client.get("/api/auth/me", headers={"Authorization": "Bearer " + auth["token"]})
    assert who.json() == actor and token_digest(auth["token"]) not in who.text
    assert client.get("/api/auth/me", headers=first).status_code == 401
    with db_conn() as db:
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1


def test_unknown_research_base_is_rejected_before_scheduling(client, register_login):
    _, headers = register_login(admin=True)
    response = client.post(
        "/api/research/collect",
        headers=headers,
        json={
            "base_id": 2**63 - 1,
            "domain": "battery",
            "month": "2026-09",
            "url": "https://www.ne-time.cn/web/article/40018",
        },
    )
    assert response.status_code == 404
    with db_conn() as db:
        assert not db.execute("SELECT 1 FROM research_sources").fetchone()
        assert not db.execute("SELECT 1 FROM ev_runs WHERE kind='research_fetch'").fetchone()
