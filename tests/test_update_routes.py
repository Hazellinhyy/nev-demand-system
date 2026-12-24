"""采集接口的权限、下载兼容性与忙锁保护。只使用随包快照。"""

import csv
import io
import threading

import pytest
from fastapi.testclient import TestClient

from backend import main, update_center
from backend.api.dependencies import current_user
from backend.param_data import HEAD

pytestmark = pytest.mark.usefixtures("isolated_local_db")

ROOT = "/api/update-center"
AH = ROOT + "/autohome"
PROTECTED = [
    ("GET", "/summary"),
    ("GET", "/compare.csv"),
    ("GET", "/snapshots/1"),
    ("POST", "/run/specs"),
    ("POST", "/stop-sweep"),
    ("PATCH", "/schedule"),
    ("GET", "/history.csv"),
    ("GET", "/nev-history.csv"),
    ("GET", "/historical-groups.csv"),
    ("GET", "/high-sales.csv"),
    ("GET", "/six-models.csv"),
    ("GET", "/audited-sales.csv"),
    ("GET", "/autohome/search"),
    ("GET", "/autohome/summary"),
    ("GET", "/autohome/pages/1"),
    ("GET", "/autohome/export"),
]


@pytest.fixture
def admin_api(monkeypatch):
    monkeypatch.setitem(
        main.app.dependency_overrides,
        current_user,
        lambda: {"id": 1, "username": "test", "role": "admin"},
    )
    return TestClient(main.app)


def test_update_routes_require_admin(monkeypatch):
    api = TestClient(main.app)
    # 保持忙锁，即使鉴权回归也不会启动真实补采。
    with update_center.LOCK:
        for method, suffix in PROTECTED:
            for role, status in [(None, 401), ("viewer", 403), ("analyst", 403)]:
                with monkeypatch.context() as patch:
                    if role:
                        patch.setitem(
                            main.app.dependency_overrides,
                            current_user,
                            lambda role=role: {"id": 1, "username": "test", "role": role},
                        )
                    body = {"enabled": False, "hours": 24} if method == "PATCH" else None
                    res = api.request(method, ROOT + suffix, json=body)
                    assert res.status_code == status, (method, suffix, role, res.status_code)


def test_spec_page_alias_and_pagination(admin_api):
    page = admin_api.get(AH + "/summary?q=5769&page=0&size=101").json()
    assert (page["page"], page["size"]) == (1, 100)
    row = next(item for item in page["items"] if item["sid"] == "5769")
    assert (row["total"], row["exact"], row["changed"]) == (
        row["n"], row["matched"], row["issue"]
    )
    url = AH + "/export?scope=page"
    response = admin_api.get(f"{url}&page_id={row['id']}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"] == 'attachment; filename="autohome_page.csv"'
    assert admin_api.get(f"{url}&idx={row['id']}&page_id=-1").content == response.content
    rows = csv.reader(io.StringIO(response.content.decode("gb18030"), newline=""))
    assert next(rows) == list(HEAD)
    assert len(list(rows)) == row["n"]
    assert admin_api.get(AH + "/pages/-1").status_code == 404
    assert admin_api.get(AH + "/export?scope=invalid").status_code == 400


def test_snapshot_exports_and_busy_lock(admin_api):
    info = admin_api.get(ROOT + "/summary").json()
    item = next(i for i in info["items"] if i["month"] == "2026-05")
    url = f"{ROOT}/snapshots/{item['id']}"
    snapshot = admin_api.get(url + "?fmt=json").json()
    assert snapshot["month"] == "2026-05"
    assert len(snapshot["rows"]) == 609
    for path, filename in [
        (url, "2026-05.csv"),
        (ROOT + "/compare.csv", "may_by_rank.csv"),
        (ROOT + "/compare.csv?mode=model", "may_by_model.csv"),
        (ROOT + "/compare.csv?mode=release", "may_review.csv"),
        (ROOT + "/high-sales.csv", "high_sales.csv"),
        (ROOT + "/six-models.csv", "six_models.csv"),
        (ROOT + "/audited-sales.csv", "audited_sales.csv"),
        (ROOT + "/historical-groups.csv", "historical_groups.csv"),
        (ROOT + "/history.csv", "validated_history.csv"),
        (ROOT + "/nev-history.csv", "nev_history.csv"),
    ]:
        response = admin_api.get(path)
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/csv; charset=utf-8"
        assert response.headers["content-disposition"] == f'attachment; filename="{filename}"'
        assert response.content
    assert admin_api.get(ROOT + "/snapshots/-1").status_code == 404
    with update_center.LOCK:
        assert admin_api.post(ROOT + "/run/specs?sid=5769").status_code == 409
        assert admin_api.get(ROOT + "/system-status").json()["busy"] is True
    assert admin_api.post(ROOT + "/stop-sweep").status_code == 409


def test_sweep_stop_retry_and_audit(admin_api, monkeypatch):
    from backend import spec_center
    from backend.core.database import db_conn
    from backend.repositories.task_repository import create_task_run, finish_task_run

    with db_conn() as conn:
        task_id = create_task_run(conn, "sweep", "test", "2026-07-01T00:00:00")
    url = f"{ROOT}/tasks/{task_id}"
    monkeypatch.setattr(spec_center, "STOP_SWEEP", threading.Event())
    starts = []

    def start(kind, actor):
        starts.append((kind, actor))
        return {"id": task_id + 1}

    monkeypatch.setattr(update_center, "start", start)
    assert admin_api.post(url + "/retry").status_code == 409
    assert not starts
    assert admin_api.post(ROOT + "/stop-sweep").status_code == 200
    assert spec_center.STOP_SWEEP.is_set()
    with db_conn() as conn:
        finish_task_run(conn, task_id, "已停止", "保留已完成记录", "2026-07-01T00:01:00")
    assert admin_api.get(url).json()["supported_actions"] == ["resume", "retry"]
    assert admin_api.post(url + "/retry").json() == {
        "retried_from": task_id, "kind": "sweep", "id": task_id + 1,
    }
    assert starts == [("sweep", "test")]
    with db_conn() as conn:
        actions = [row[0] for row in conn.execute("SELECT action FROM audit_logs ORDER BY id")]
    assert actions == ["update_center.stop_sweep", "update_center.retry.sweep"]


def test_busy_lock_does_not_consume_schedule(monkeypatch):
    from backend.core.database import db_conn
    from backend.repositories.task_repository import get_scheduler_config, update_scheduler_config
    from backend.services.scheduler_service import run_scheduler_tick

    starts = []
    monkeypatch.setattr(update_center, "start", lambda *args: starts.append(args))
    with db_conn() as conn:
        update_scheduler_config(conn, True, 24, 0)
    with update_center.LOCK:
        run_scheduler_tick()
        assert not starts
        with db_conn() as conn:
            assert get_scheduler_config(conn)["next_run"] == 0
    run_scheduler_tick()
    run_scheduler_tick()
    assert starts == [("both", "定时任务")]
