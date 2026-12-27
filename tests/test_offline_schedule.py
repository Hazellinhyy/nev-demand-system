"""启动真实计划线程。捕获所有出站采集尝试，只写临时库。"""

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.core.database import db_conn
from backend.repositories import task_repository as task
from backend.services import auth_service, market_service, scheduler_service, update_worker

ROOT = "/api/update-center"


@pytest.fixture
def admin(isolated_local_db):
    credentials = {"username": "offline_test", "password": "TestPass123"}
    auth_service.initialize_admin(**credentials)
    response = TestClient(main.app).post("/api/auth/login", json=credentials)
    response.raise_for_status()
    return TestClient(
        main.app,
        base_url="http://testserver" + ROOT + "/",
        headers={"Authorization": "Bearer " + response.json()["token"]},
    )


def tick():
    with db_conn() as c:
        c.execute("UPDATE ev_config SET next_run=1")
    scheduler_service.run_scheduler_tick()
    assert update_worker.LOCK.acquire(timeout=15)
    update_worker.LOCK.release()
    with db_conn() as c:
        next_run = task.get_scheduler_config(c)["next_run"]
        assert next_run is not None and next_run > 1
        return task.list_recent_task_runs(c, 1)[0]


def test_offline_automatic_update(admin, monkeypatch):
    calls = []

    def no_network(*args, **kwargs):
        calls.append(args)
        raise RuntimeError("断网")

    monkeypatch.setattr(update_worker, "sales_job", no_network)
    monkeypatch.setattr(update_worker.sc, "run", no_network)
    cfg = {"enabled": True, "hours": 24}
    assert admin.patch("schedule", json={**cfg, "update_mode": "bad"}).status_code == 400
    assert admin.patch("schedule", json={**cfg, "update_mode": "offline"}).status_code == 200
    assert admin.patch("schedule", json=cfg).json()["update_mode"] == "offline"
    empty = tick()
    assert empty["state"] == "无变化" and empty["kind"] == "offline"
    summary = admin.get("summary").json()
    assert summary["offline"]["file_count"] == 0
    idx = next(
        s["id"] for s in summary["snapshots"] if s["month"] == "2026-10" and s["state"] == "已入库"
    )
    package = admin.get(f"snapshots/{idx}?fmt=package")
    assert package.status_code == 200 and package.headers["content-type"] == "application/json"
    assert admin.post("offline-packages", files={"file": ("bad", b"{}")}).status_code == 400
    with db_conn() as c:
        c.execute("UPDATE ev_snapshots SET state='对照样本' WHERE month='2026-10'")
    update_worker.reload_view()
    assert market_service.get_versions()["extended"] == "2026-09"
    for created in (True, False):
        data = admin.post("offline-packages", files={"file": ("../file", package.content)}).json()
        assert data["created"] == created and data["row_count"] == 629
    assert admin.get("summary").json()["offline"]["file_count"] == 1
    # 到件触发独立于定期复查。锁忙不吞掉通知，重复扫描不再产生任务。
    with db_conn() as c:
        next_check = task.get_scheduler_config(c)["next_run"]
    with update_worker.LOCK:
        scheduler_service.run_scheduler_tick()
    scheduler_service.run_scheduler_tick()
    assert update_worker.LOCK.acquire(timeout=15)
    update_worker.LOCK.release()
    with db_conn() as c:
        added = task.list_recent_task_runs(c, 1)[0]
        assert task.get_scheduler_config(c)["next_run"] == next_check
    scheduler_service.run_scheduler_tick()
    assert not update_worker.LOCK.locked()
    with db_conn() as c:
        assert task.list_recent_task_runs(c, 1)[0]["id"] == added["id"]
    assert added["trigger_source"] == "scheduled" and added["state"] == "已入库"
    assert market_service.get_versions()["extended"] == "2026-10"
    assert tick()["state"] == "无变化"
    assert not calls
    assert len(market_service.get_extended_sales()) == 71717


@pytest.mark.parametrize("mode", ["auto", "online"])
def test_online_policy(admin, monkeypatch, mode):
    from backend.services import offline_sales

    calls = []

    def step(name):
        def perform(*args, **kwargs):
            calls.append(name)
            return "无变化", "测试"

        return perform

    monkeypatch.setattr(offline_sales, "publish_pending", step("离线"))
    monkeypatch.setattr(update_worker, "sales_job", step("销量"))
    monkeypatch.setattr(update_worker.sc, "run", step("配置"))
    admin.patch(
        "schedule", json={"enabled": True, "hours": 48, "update_mode": mode}
    ).raise_for_status()
    assert tick()["kind"] == "both"
    assert calls == (["离线"] if mode == "auto" else []) + ["销量", "配置"]
