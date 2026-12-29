"""应用装配、生命周期、静态资源和迁移的集成约束。"""

import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
from collections import Counter
from contextlib import closing
from pathlib import Path

from fastapi.routing import APIRoute, APIRouter
from fastapi.testclient import TestClient

from backend import app as application
from backend.api.dependencies import current_user, require_admin, require_analyst, session_user
from backend.core import config
from backend.db import migrator
from backend.services import scheduler_service
from backend.services import spec_service as spec_center


def _business_routes(routes):
    for route in routes:
        # FastAPI 既支持展开后的 APIRoute，也支持延迟装配的子路由。
        if isinstance(route, APIRoute) and route.path.startswith("/api/"):
            assert route.methods, route.path
            yield route, route.methods
        elif isinstance(child := getattr(route, "original_router", None), APIRouter):
            yield from _business_routes(child.routes)


def _operations(routes):
    for route, methods in _business_routes(routes):
        for method in methods:
            yield route.path, method.lower()


def test_bundled_study_can_be_verified_on_desktop():
    from backend.services.recommendation_study import read_study

    assert b'"frozen_digest"' in read_study()


def test_documented_api_and_access_levels():
    """接口表逐项与 FastAPI 装配后的方法、路径和角色依赖核对。"""
    doc = (Path(__file__).resolve().parents[1] / "docs" / "API兼容性清单.md").read_text(
        encoding="utf-8"
    )
    rows = re.findall(r"^\| `([A-Z]+)` \| `(/api/[^\x60]+)` \| (公开|登录|分析|管理) \|", doc, re.M)
    documented = {(method, path): role for method, path, role in rows}
    assert len(documented) == len(rows)
    guards = {
        session_user: "登录",
        current_user: "登录",
        require_analyst: "分析",
        require_admin: "管理",
    }
    actual = {}
    for route, methods in _business_routes(application.create_app().routes):
        roles = {
            guards[dependency.call]
            for dependency in route.dependant.dependencies
            if dependency.call in guards
        }
        assert len(roles) <= 1
        for method in methods:
            actual[method, route.path] = next(iter(roles), "公开")
    assert actual == documented
    totals = re.findall(r"^\| (公开|登录|分析|管理) \|[^\n]*\| (\d+) \|$", doc, re.M)
    assert {role: int(count) for role, count in totals} == Counter(actual.values())
    assert f"{len({path for _, path in actual})} 个业务路径、{len(actual)} 个业务操作" in doc


def test_app_factory_and_lifecycle(isolated_local_db, monkeypatch):
    calls = []
    initialize = application.init_update_db

    def tracked_init():
        calls.append(config.get_db_file())
        initialize()

    monkeypatch.setattr(application, "init_update_db", tracked_init)
    first, second = application.create_app(), application.create_app()
    assert first is not second and not calls
    for app in (first, second):
        paths = app.openapi()["paths"]
        actual = list(_operations(app.routes))
        assert len(paths) == 81
        assert len(actual) == len(set(actual)) == 84
        assert {
            ("/api/market/overview", "get"),
            ("/api/market/freshness", "get"),
            ("/api/market/ask", "post"),
            ("/api/forecast/ask", "post"),
            ("/api/market/vehicle", "get"),
            ("/api/market/ranking", "get"),
            ("/api/market/export.csv", "get"),
            ("/api/forecast/history", "get"),
            ("/api/forecast/context", "get"),
            ("/api/forecast/reports", "post"),
            ("/api/forecast-runs/{run_id}/report.pdf", "get"),
            ("/api/forecast-runs/{run_id}/outcomes", "get"),
            ("/api/forecast-runs/{run_id}/inventory-plan", "post"),
            ("/api/forecast/recommendation", "get"),
            ("/api/forecast/recommendation/study", "get"),
            ("/api/research/comparison", "post"),
            ("/api/data-quality/issues", "get"),
            ("/api/data-quality/energy-review", "get"),
            ("/api/forecast/recommendation/windows", "get"),
            ("/api/admin/data-versions", "get"),
            ("/api/admin/users", "post"),
            ("/api/update-center/offline-packages", "post"),
            ("/api/update-center/snapshots/{idx}/verify", "get"),
            ("/api/auth/change-password", "post"),
        } <= set(actual)
        assert set(actual) == {(path, method) for path, item in paths.items() for method in item}

    def workers():
        return [t for t in threading.enumerate() if t.name == "nev-scheduler"]

    try:
        with TestClient(first) as a:
            assert len(workers()) == 1
            with TestClient(second) as b:
                scheduler_service.start_scheduler_worker()
                assert len(workers()) == 1
                assert a.get("/api/versions").json() == b.get("/api/versions").json()
            assert len(workers()) == 1
            assert calls == [isolated_local_db]
        assert workers() == []
    finally:
        spec_center.STOP_SWEEP.clear()


def test_imports_do_not_touch_database(tmp_path):
    db = tmp_path / "untouched.db"
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import backend.services.scheduler_service, backend.services.history_service, "
            "backend.services.spec_service, backend.services.update_worker, backend.main",
        ],
        env={**os.environ, "NEV_DB_FILE": str(db)},
        cwd=config.ROOT,
        check=True,
    )
    assert not db.exists()


def test_vue_only_application():
    client = TestClient(application.create_app())
    for url in ("/", "/web/", "/web/index.html"):
        response = client.get(url)
        assert response.content == (config.WEB_DIST / "index.html").read_bytes()
        assert response.headers["cache-control"] == "no-cache"
        assert response.headers["x-request-id"]
    for url in (
        "/legacy",
        "/legacy/",
        "/static/index.html",
        "/static/app.js",
        "/static/style.css",
        "/web/assets/missing.js",
        "/api/does-not-exist",
    ):
        assert client.get(url).status_code == 404


def test_upgrade_0004_copy_to_research_schema(tmp_path, monkeypatch):
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    for path in migrator.MIGRATIONS_DIR.glob("000[1-4]_*.sql"):
        shutil.copyfile(path, migrations / path.name)
    source = tmp_path / "old.db"
    with monkeypatch.context() as old:
        old.setattr(migrator, "MIGRATIONS_DIR", migrations)
        assert len(migrator.run_migrations(source)) == 4
    with closing(sqlite3.connect(source)) as conn, conn:
        conn.execute(
            "INSERT INTO users(username,password_hash,salt,role,created_at) "
            "VALUES('legacy','test','test','viewer','2026-01-01')"
        )
        conn.execute(
            "INSERT INTO forecast_runs(user_id,vehicle,horizon,algorithm,result_json,created_at) "
            "VALUES(1,'Model Y',5,'SARIMA','{}','2026-01-02')"
        )
    target = tmp_path / "upgrade.db"
    shutil.copyfile(source, target)
    assert migrator.run_migrations(target) == [
        "0005_research.sql",
        "0006_task_provenance.sql",
        "0007_user_access.sql",
        "0008_update_mode.sql",
    ]
    assert migrator.run_migrations(target) == []
    with closing(sqlite3.connect(target)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone() == (8,)
        assert conn.execute("SELECT COUNT(*) FROM research_releases").fetchone() == (0,)
        assert conn.execute(
            "SELECT username,role,vehicle,horizon,result_json FROM users u "
            "JOIN forecast_runs r ON u.id=r.user_id"
        ).fetchall() == [("legacy", "viewer", "Model Y", 5, "{}")]
