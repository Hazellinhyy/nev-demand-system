from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi import HTTPException

from backend.core import config
from backend.core.database import db_conn
from backend.services import auth_service


def test_public_showcase_accounts_cannot_be_created_in_regular_database(client):
    with pytest.raises(ValueError, match="临时答辩环境"):
        auth_service.initialize_showcase()
    with db_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def test_versions_only_reports_the_initialized_showcase_database(client, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SHOWCASE_DB", None)
    monkeypatch.setattr(config, "PROFILE", "showcase")
    before = client.get("/api/versions").json()
    assert before["showcase"] is False
    auth_service.initialize_showcase()
    for version in ("baseline", "extended"):
        response = client.get("/api/versions", headers={"X-NEV-Version": version})
        assert response.status_code == 200
        assert response.json() == {**before, "showcase": True}
        assert response.json()["showcase"] is True

    for profile in ("local", "demo", "dev"):
        monkeypatch.setattr(config, "PROFILE", profile)
        assert client.get("/api/versions?showcase=true").json() == before
    monkeypatch.setattr(config, "PROFILE", "showcase")
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "other.db")
    assert client.get("/api/versions").json() == before
    assert not config.get_db_file().exists()


def test_first_and_later_public_accounts_are_viewers(register_login):
    first, _ = register_login()
    second, _ = register_login()
    assert first["role"] == "viewer"
    assert second["role"] == "viewer"


def test_admin_can_assign_viewer_and_deactivate_user(client, register_login):
    admin, admin_h = register_login(admin=True)
    analyst, _ = register_login()
    users = client.get("/api/admin/users", headers=admin_h)
    assert users.status_code == 200
    target = next(x for x in users.json()["items"] if x["username"] == analyst["username"])
    changed = client.patch(
        f"/api/admin/users/{target['id']}", headers=admin_h, json={"role": "viewer"}
    )
    assert changed.status_code == 200
    assert changed.json()["role"] == "viewer"
    deactivated = client.patch(
        f"/api/admin/users/{target['id']}", headers=admin_h, json={"is_active": False}
    )
    assert deactivated.status_code == 200


def test_non_admin_cannot_manage_users_or_review_datasets(client, register_login):
    admin, admin_h = register_login(admin=True)
    analyst, analyst_h = register_login()
    users = client.get("/api/admin/users", headers=admin_h).json()["items"]
    target = next(x for x in users if x["username"] == analyst["username"])
    client.patch(f"/api/admin/users/{target['id']}", headers=admin_h, json={"role": "analyst"})
    analyst_login = client.post(
        "/api/auth/login",
        json={"username": analyst["username"], "password": "TestPass123"},
    )
    analyst_h = {"Authorization": "Bearer " + analyst_login.json()["token"]}
    assert client.get("/api/admin/users", headers=analyst_h).status_code == 403
    upload = client.post(
        "/api/datasets/upload",
        headers=analyst_h,
        files={"file": ("tiny.csv", b"a,b\n1,2\n", "text/csv")},
    )
    assert upload.status_code == 200
    dataset_id = upload.json()["id"]
    assert (
        client.patch(
            f"/api/admin/datasets/{dataset_id}/review",
            headers=analyst_h,
            json={"decision": "approve"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/admin/datasets/{dataset_id}/review",
            headers=admin_h,
            json={"decision": "approve"},
        ).status_code
        == 200
    )
    assert client.delete(f"/api/datasets/{dataset_id}", headers=analyst_h).status_code == 403
    assert client.delete(f"/api/datasets/{dataset_id}", headers=admin_h).status_code == 200


def test_viewer_cannot_upload_forecast_or_compare(client, register_login):
    admin, admin_h = register_login(admin=True)
    analyst, analyst_h = register_login()
    users = client.get("/api/admin/users", headers=admin_h).json()["items"]
    analyst_row = next(x for x in users if x["username"] == analyst["username"])
    assert (
        client.patch(
            f"/api/admin/users/{analyst_row['id']}",
            headers=admin_h,
            json={"role": "viewer"},
        ).status_code
        == 200
    )
    # Re-login to obtain a session after role update; role is read from the DB per request.
    viewer_login = client.post(
        "/api/auth/login",
        json={"username": analyst["username"], "password": "TestPass123"},
    )
    viewer_h = {"Authorization": "Bearer " + viewer_login.json()["token"]}
    assert (
        client.get("/api/compare", params={"vehicle": "唐新能源"}, headers=viewer_h).status_code
        == 403
    )
    assert (
        client.post(
            "/api/datasets/upload",
            headers=viewer_h,
            files={"file": ("x.csv", b"a\n1\n", "text/csv")},
        ).status_code
        == 403
    )


def test_analyst_can_compare_save_and_admin_can_publish_for_viewer(client, register_login):
    admin, admin_h = register_login(admin=True)
    analyst, analyst_h = register_login()
    users = client.get("/api/admin/users", headers=admin_h).json()["items"]
    analyst_row = next(x for x in users if x["username"] == analyst["username"])
    client.patch(
        f"/api/admin/users/{analyst_row['id']}",
        headers=admin_h,
        json={"role": "analyst"},
    )
    analyst_login = client.post(
        "/api/auth/login",
        json={"username": analyst["username"], "password": "TestPass123"},
    )
    analyst_h = {"Authorization": "Bearer " + analyst_login.json()["token"]}
    comp = client.get(
        "/api/compare",
        params={"vehicle": "唐新能源", "horizon": 3, "energy_type": "新能源汽车"},
        headers=analyst_h,
    )
    assert comp.status_code == 200
    payload = comp.json()
    best = next(x for x in payload["results"] if x["algorithm"] == payload["best_by_rmse"])
    saved = client.post(
        "/api/forecast-runs",
        headers=analyst_h,
        json={
            "vehicle": payload["vehicle"],
            "horizon": 3,
            "algorithm": best["algorithm"],
            "metrics": best,
        },
    )
    assert saved.status_code == 200
    rid = saved.json()["id"]
    assert (
        client.patch(
            f"/api/admin/forecast-runs/{rid}/publish",
            headers=admin_h,
            json={"published": True},
        ).status_code
        == 200
    )
    viewer, viewer_h = register_login()
    users = client.get("/api/admin/users", headers=admin_h).json()["items"]
    viewer_row = next(x for x in users if x["username"] == viewer["username"])
    assert (
        client.patch(
            f"/api/admin/users/{viewer_row['id']}",
            headers=admin_h,
            json={"role": "viewer"},
        ).status_code
        == 200
    )
    public_runs = client.get("/api/forecast-runs", headers=viewer_h)
    assert public_runs.status_code == 200
    assert len(public_runs.json()["items"]) == 1
    assert "result" in public_runs.json()["items"][0]


def test_experiment_export_requires_login(client):
    r = client.get("/api/experiment/export.xlsx", params={"vehicle": "唐新能源", "horizon": 3})
    assert r.status_code == 401


def test_last_enabled_admin_cannot_be_demoted_or_disabled(client, register_login):
    admin, admin_h = register_login(admin=True)
    users = client.get("/api/admin/users", headers=admin_h).json()["items"]
    admin_row = next(x for x in users if x["username"] == admin["username"])
    demote = client.patch(
        f"/api/admin/users/{admin_row['id']}", headers=admin_h, json={"role": "viewer"}
    )
    assert demote.status_code == 400
    disable = client.patch(
        f"/api/admin/users/{admin_row['id']}",
        headers=admin_h,
        json={"is_active": False},
    )
    assert disable.status_code == 400


def test_disabled_account_cannot_login(client, register_login):
    admin, admin_h = register_login(admin=True)
    user, _ = register_login()
    rows = client.get("/api/admin/users", headers=admin_h).json()["items"]
    target = next(x for x in rows if x["username"] == user["username"])
    assert (
        client.patch(
            f"/api/admin/users/{target['id']}",
            headers=admin_h,
            json={"is_active": False},
        ).status_code
        == 200
    )
    login = client.post(
        "/api/auth/login",
        json={"username": user["username"], "password": "TestPass123"},
    )
    assert login.status_code == 403


def test_bearer_logout_invalidates_only_current_session(client, register_login):
    user, first = register_login()
    _, second = register_login()
    assert client.get("/api/auth/me", headers=first).json()["id"] == user["id"]
    assert client.post("/api/auth/logout", headers=first).json() == {"logged_out": True}
    assert client.get("/api/auth/me", headers=first).status_code == 401
    assert client.get("/api/auth/me", headers=second).status_code == 200
    assert client.post("/api/auth/logout", headers=first).status_code == 200


def test_local_initialization_does_not_grant_or_replace_existing_accounts(client, register_login):
    with db_conn() as conn:
        assert client.get("/api/versions").status_code == 200
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    viewer, auth = register_login()
    assert client.get("/api/admin/users", headers=auth).status_code == 403
    with pytest.raises(HTTPException) as duplicate:
        auth_service.initialize_admin(viewer["username"], "OtherTest123")
    assert duplicate.value.status_code == 409
    assert client.get("/api/auth/me", headers=auth).json()["role"] == "viewer"
    gate = Barrier(2)

    def initiate(i):
        gate.wait(timeout=10)
        try:
            return auth_service.initialize_admin(f"test_admin{i}", "Temporary123")["role"]
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(initiate, (1, 2)))
    assert set(results) == {"admin", 409}
    with db_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0] == 1
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM audit_logs WHERE action='user.init_admin'"
            ).fetchone()[0]
            == 1
        )
    payload = {"username": "attempt", "password": "not-in-response"}
    for extra in ({"role": "admin"}, {"is_active": True}, {"must_change_password": False}):
        res = client.post("/api/auth/register", json={**payload, **extra})
        assert res.status_code == 422 and payload["password"] not in res.text
    assert client.post("/api/auth/register", json=payload).json()["role"] == "viewer"


def _login(client, credentials):
    response = client.post("/api/auth/login", json=credentials)
    assert response.status_code == 200
    data = response.json()
    return data["user"], {"Authorization": "Bearer " + data["token"]}


def test_admin_creation_first_password_change_and_login_stamp(client, register_login):
    manager, actor = register_login(admin=True)
    _, viewer = register_login()
    accounts = "/api/admin/users"
    change = "/api/auth/change-password"
    credentials = {"username": "managed_member", "password": "first-test-secret"}
    for h, status in (({}, 401), (viewer, 403)):
        assert client.post(accounts, headers=h, json=credentials).status_code == status
    response = client.post(accounts, headers=actor, json={**credentials, "role": "admin"})
    assert response.status_code == 200
    assert not any(
        v in response.text for v in (credentials["password"], "salt", "password_hash", "token")
    )
    target = response.json()
    assert target["role"] == "admin" and target["must_change_password"]
    assert target["last_login_at"] is None
    assert client.post(accounts, headers=actor, json=credentials).status_code == 409
    assert client.get("/api/auth/me", headers=actor).json() == manager
    assert (
        client.post("/api/auth/login", json={**credentials, "password": "incorrect"}).status_code
        == 401
    )

    def listed():
        result = client.get(accounts, headers=actor, params={"q": "managed_mem"}).json()
        assert result["total"] == 1
        return result["items"][0]

    assert listed()["last_login_at"] is None
    user, first = _login(client, credentials)
    _, second = _login(client, credentials)
    assert user["must_change_password"] and client.get("/api/auth/me", headers=first).json() == user
    assert listed()["last_login_at"] is not None
    assert client.get("/api/overview", headers=first).status_code == 200
    for path in (
        accounts,
        "/api/admin/audit-logs",
        "/api/algorithms",
        "/api/forecast-runs",
        "/api/research/overview",
        "/api/datasets",
    ):
        assert client.get(path, headers=first).status_code == 403
    assert (
        client.patch(
            f"{accounts}/{manager['id']}", headers=first, json={"role": "viewer"}
        ).status_code
        == 403
    )
    new = "second-test-secret"
    body = {"current_password": credentials["password"], "new_password": new}
    for invalid, status in (
        ({"current_password": "incorrect"}, 400),
        ({"new_password": credentials["password"]}, 400),
        ({"new_password": "bad"}, 400),
        ({"user_id": manager["id"]}, 422),
    ):
        attempt = client.post(change, headers=first, json={**body, **invalid})
        assert attempt.status_code == status
        assert credentials["password"] not in attempt.text and new not in attempt.text
    assert client.post(change, headers=first, json=body).json() == {"logged_out": True}
    for headers in (first, second):
        assert client.get("/api/auth/me", headers=headers).status_code == 401
    assert client.post("/api/auth/login", json=credentials).status_code == 401
    user, after = _login(client, {**credentials, "password": new})
    assert not user["must_change_password"] and user["role"] == "admin"
    assert client.get(accounts, headers=after).status_code == 200
    assert (
        client.post(
            change,
            headers=after,
            json={"current_password": new, "new_password": "subsequent-secret"},
        ).status_code
        == 200
    )
    assert client.get("/api/auth/me", headers=after).status_code == 401
    assert client.get("/api/auth/me", headers=actor).json() == manager
    audit = client.get("/api/admin/audit-logs", headers=actor, params={"target_id": target["id"]})
    assert all(
        value not in audit.text for value in (credentials["password"], new, "subsequent-secret")
    )
    assert [r["action"] for r in audit.json()["items"]] == [
        "user.change_password",
        "user.change_password",
        "user.create",
    ]


def test_strict_account_edits_idempotency_and_session_scope(client, register_login):
    _, actor = register_login(admin=True)
    user, member = register_login()
    accounts = "/api/admin/users"
    path = f"{accounts}/{user['id']}"
    observed = client.get(accounts, headers=actor).json()["items"][1]
    for invalid in (
        {},
        {"is_active": 0},
        {"is_active": "false"},
        {"is_active": None},
        {"role": None},
        {"role": "guest"},
        {"version": 1},
        {"version": None, "role": "admin"},
        {"role": "viewer", "extra": "no"},
    ):
        assert client.patch(path, headers=actor, json=invalid).status_code == 422
    assert (
        client.patch(f"{accounts}/999", headers=actor, json={"is_active": False}).status_code == 404
    )
    body = {"role": "admin", "version": observed["version"]}
    active = client.patch(path, headers=actor, json=body).json()
    assert active["version"] == body["version"] + 1
    assert client.get(accounts, headers=member).status_code == 200
    assert client.patch(path, headers=actor, json={"role": "admin"}).json() == active
    assert (
        client.patch(
            path, headers=actor, json={"role": "analyst", "version": body["version"]}
        ).status_code
        == 409
    )
    assert client.patch(path, headers=actor, json={"is_active": False}).status_code == 200
    assert client.get(accounts, headers=member).status_code == 401
    assert client.patch(path, headers=actor, json={"role": "analyst"}).status_code == 200
    assert client.patch(path, headers=actor, json={"is_active": True}).status_code == 200
    assert client.get("/api/auth/me", headers=member).status_code == 401
    user2, fresh = _login(client, {"username": user["username"], "password": "TestPass123"})
    assert user2["role"] == "analyst"
    assert client.get(accounts, headers=fresh).status_code == 403
    events = client.get(
        "/api/admin/audit-logs", headers=actor, params={"target_id": user["id"]}
    ).json()["items"]
    assert [event["action"] for event in events] == [
        "user.enable",
        "user.role",
        "user.disable",
        "user.role",
        "user.register",
    ]
    assert "普通用户" in events[3]["detail"] and "管理员" in events[3]["detail"]


def test_account_change_and_audit_are_atomic(client, register_login):
    _, actor = register_login(admin=True)
    user, auth = register_login()
    with db_conn() as conn:
        conn.execute("""CREATE TRIGGER fail_audit BEFORE INSERT ON audit_logs BEGIN
                         SELECT RAISE(ABORT, 'simulated'); END""")
    res = client.patch(f"/api/admin/users/{user['id']}", headers=actor, json={"is_active": False})
    assert res.status_code == 500
    assert client.get("/api/auth/me", headers=auth).json() == user
    with db_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0] == 2


def test_concurrent_admin_edits_recheck_actor_and_version(client, register_login):
    first, a = register_login(admin=True)
    second, b = register_login()
    other, _ = register_login()
    prefix = "/api/admin/users/"
    assert (
        client.patch(prefix + str(second["id"]), headers=a, json={"role": "admin"}).status_code
        == 200
    )
    barrier = Barrier(2)

    def patch(args):
        headers, uid, payload = args
        barrier.wait(timeout=10)
        return client.patch(prefix + str(uid), headers=headers, json=payload).status_code

    version = client.get("/api/admin/users", headers=a).json()["items"][2]["version"]
    with ThreadPoolExecutor(2) as pool:
        codes = pool.map(
            patch,
            (
                (a, other["id"], {"role": "analyst", "version": version}),
                (b, other["id"], {"is_active": False, "version": version}),
            ),
        )
        assert sorted(codes) == [200, 409]
        codes = pool.map(
            patch, ((a, second["id"], {"role": "viewer"}), (b, first["id"], {"role": "viewer"}))
        )
        assert sorted(codes) == [200, 403]
    with db_conn() as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM users WHERE role='admin' AND is_active=1"
            ).fetchone()[0]
            == 1
        )


def test_account_and_audit_search_totals(client, register_login):
    manager, auth = register_login(admin=True)
    user, _ = register_login()
    with db_conn() as conn:
        conn.executemany(
            """INSERT INTO users(username,password_hash,salt,role,is_active,created_at)
            VALUES(?, 'unused','unused','analyst',?, '2026-01-01')""",
            [(f"staff_{i:03}", i % 2) for i in range(30)],
        )
        conn.executemany(
            """INSERT INTO audit_logs(actor_id,actor_username,action,target_type,target_id,result,detail,created_at)
            VALUES(?,?,'user.update','user',?,'success',?,'2026-01-15T01:00:00+00:00')""",
            [
                (manager["id"], manager["username"], str(user["id"]), f"旧记录 {i}")
                for i in range(125)
            ],
        )
    users = "/api/admin/users"
    audit = "/api/admin/audit-logs"
    for path in [users, audit]:
        assert client.get(path, headers=auth, params={"page_size": 101}).status_code == 422
    assert len(client.get(users, headers=auth).json()["items"]) == 32
    filtered = client.get(
        users,
        headers=auth,
        params={"q": "STAFF_", "is_active": False, "role": "analyst", "page_size": 10, "page": 2},
    ).json()
    assert filtered["total"] == 15 and len(filtered["items"]) == 5
    assert [row["username"] for row in filtered["items"]] == [
        f"staff_{i:03}" for i in range(20, 30, 2)
    ]
    assert filtered["summary"] == {"total": 32, "active": 17, "inactive": 15, "active_admins": 1}
    legacy = client.get(audit, headers=auth, params={"limit": 100}).json()
    assert len(legacy["items"]) == legacy["total"] == 100 and legacy["matched_total"] == 127
    params = {
        "actor": manager["username"],
        "target": user["username"],
        "action": "user.update",
        "result": "success",
        "page": 7,
        "page_size": 20,
        "start": "2026-01-15T08:00:00+08:00",
        "end": "2026-01-15T10:00:00+08:00",
    }
    report = client.get(audit, headers=auth, params=params).json()
    assert report["matched_total"] == 125 and len(report["items"]) == 5
    assert [row["detail"] for row in report["items"]] == [f"旧记录 {i}" for i in reversed(range(5))]
    assert all(row["target_username"] == user["username"] for row in report["items"])
    for change in (
        {"actor": user["username"]},
        {"target": manager["username"]},
        {"result": "failed"},
        {"end": "2026-01-15T08:59:00+08:00"},
    ):
        assert (
            client.get(audit, headers=auth, params={**params, **change}).json()["matched_total"]
            == 0
        )
