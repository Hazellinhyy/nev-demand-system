"""请求标识可关联路由和异常位置，不记录 HTTP 数据或异常正文。"""

import logging
import re
import sqlite3
from contextlib import closing

from fastapi import Request
from fastapi.testclient import TestClient

from backend.app import _build_base_app


def test_request_id_and_safe_failure_logging(caplog, isolated_local_db):
    from backend import main

    client = TestClient(main.app)
    caplog.set_level(logging.WARNING, logger="nev.requests")
    headers = {
        "X-Request-ID": "client-secret",
        "Authorization": "Bearer token-secret",
        "Cookie": "id=cookie-secret",
    }
    results = [
        client.get("/api/forecast-runs/853162?user=query-secret", headers=headers),
        client.post("/api/auth/login", json=["user-secret", "password-secret"], headers=headers),
        client.get("/path-secret", headers=headers),
        client.get("/api/health", headers=headers),
    ]
    assert [r.status_code for r in results] == [401, 422, 404, 200]
    assert results[0].json()["detail"]
    assert isinstance(results[1].json()["detail"], list)
    ids = [r.headers["X-Request-ID"] for r in results]
    assert all(re.fullmatch("[0-9a-f]{32}", rid) for rid in ids)
    assert len(set(ids)) == 4
    assert [r.message for r in caplog.records if r.name == "nev.requests"] == [
        f"request_id={ids[0]} status=401 route=/api/forecast-runs/{{run_id}}",
        f"request_id={ids[1]} status=422 route=/api/auth/login",
        f"request_id={ids[2]} status=404 route=<unmatched>",
    ]
    assert "secret" not in caplog.text


def test_unhandled_error_has_request_id_and_no_exception_text(caplog):
    app = _build_base_app()
    seen = []

    @app.get("/example/{value}")
    def example(value: str, request: Request):
        seen.append(request.state.request_id)
        raise ValueError(value)

    with caplog.at_level(logging.ERROR, logger="nev.requests"):
        response = TestClient(app).get("/example/private-value")
    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    assert seen == [response.headers["X-Request-ID"]]
    assert (
        f"request_id={response.headers['X-Request-ID']} status=500 route=/example/{{value}}"
        in caplog.text
    )
    assert "error=ValueError" in caplog.text
    assert "private-value" not in caplog.text


def test_database_busy_reports_temporary_failure_without_replaying_write(tmp_path, caplog):
    app = _build_base_app()
    database = tmp_path / "private-name.sqlite"
    attempts = []

    @app.post("/api/write")
    def write():
        attempts.append(1)
        with closing(sqlite3.connect(database, timeout=0)) as writer:
            writer.execute("BEGIN IMMEDIATE")
        return {"ok": True}

    with closing(sqlite3.connect(database)) as blocker:
        blocker.execute("BEGIN IMMEDIATE")
        client = TestClient(app)
        response = client.post("/api/write")
        assert response.status_code == 503 and "数据库繁忙" in response.json()["detail"]
        assert response.headers["Retry-After"] == "3"
        assert "no-store" in response.headers["Cache-Control"]
        assert response.headers["X-Request-ID"] in caplog.text and len(attempts) == 1
        assert "error=OperationalError" in caplog.text
        assert "private-name" not in caplog.text and "database is locked" not in caplog.text
        blocker.rollback()
        assert client.post("/api/write").json() == {"ok": True}
