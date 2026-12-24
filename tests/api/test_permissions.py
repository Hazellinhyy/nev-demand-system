def test_first_account_admin_second_account_viewer(register_login):
    first, _ = register_login()
    second, _ = register_login()
    assert first["role"] == "admin"
    assert second["role"] == "viewer"


def test_admin_can_assign_viewer_and_deactivate_user(client, register_login):
    admin, admin_h = register_login()
    analyst, _ = register_login()
    users = client.get("/api/admin/users", headers=admin_h)
    assert users.status_code == 200
    target = next(
        x for x in users.json()["items"] if x["username"] == analyst["username"]
    )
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
    admin, admin_h = register_login()
    analyst, analyst_h = register_login()
    users = client.get("/api/admin/users", headers=admin_h).json()["items"]
    target = next(x for x in users if x["username"] == analyst["username"])
    client.patch(
        f"/api/admin/users/{target['id']}", headers=admin_h, json={"role": "analyst"}
    )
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
    assert (
        client.delete(f"/api/datasets/{dataset_id}", headers=analyst_h).status_code
        == 403
    )
    assert (
        client.delete(f"/api/datasets/{dataset_id}", headers=admin_h).status_code == 200
    )


def test_viewer_cannot_upload_forecast_or_compare(client, register_login):
    admin, admin_h = register_login()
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
        client.get(
            "/api/compare", params={"vehicle": "唐新能源"}, headers=viewer_h
        ).status_code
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
    admin, admin_h = register_login()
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
    best = next(
        x for x in payload["results"] if x["algorithm"] == payload["best_by_rmse"]
    )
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
    # Third account defaults to viewer; administrator role assignment is explicitly tested above.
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
    r = client.get(
        "/api/experiment/export.xlsx", params={"vehicle": "唐新能源", "horizon": 3}
    )
    assert r.status_code == 401


def test_last_enabled_admin_cannot_be_demoted_or_disabled(client, register_login):
    admin, admin_h = register_login()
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
    admin, admin_h = register_login()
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
