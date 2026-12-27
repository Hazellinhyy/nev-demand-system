"""后台任务的信号、权限、登记与审计须对应同一个请求和任务。"""

import sqlite3
from threading import Event

import pytest
from fastapi import HTTPException

from backend.core.database import db_conn
from backend.repositories import task_repository as tasks
from backend.services import spec_service, update_service, update_worker


def _arrange(monkeypatch, action):
    calls = []
    stop = Event()
    parent = None
    monkeypatch.setattr(spec_service, "STOP_SWEEP", stop)
    monkeypatch.setattr(
        update_worker.offline_sales,
        "publish_pending",
        lambda *args, **kwargs: calls.append(args) or ("无变化", "已检查"),
    )
    with db_conn() as c:
        if action == "retry":
            parent = tasks.create_task_run(
                c,
                "offline",
                "test",
                "2026-12-26",
                state="失败",
                context={"sales_cutoff": "2026-12"},
            )
        elif action == "stop":
            tasks.create_task_run(c, "sweep", "test", "2026-12-26", targets=["123"])
        before = tasks.list_recent_task_runs(c)

    def invoke(user):
        try:
            if action == "run":
                update_service.run_task("offline", None, 8, user)
            elif action == "retry":
                assert parent is not None
                update_service.retry_or_resume_task(parent, user)
            else:
                update_service.stop_sweep(user)
        finally:
            assert update_worker.LOCK.acquire(timeout=10)
            update_worker.LOCK.release()

    def unchanged():
        assert not calls and not stop.is_set()
        with db_conn() as c:
            assert tasks.list_recent_task_runs(c) == before
            assert not c.execute(
                "SELECT 1 FROM audit_logs WHERE action LIKE 'update_center.%'"
            ).fetchall()

    return invoke, unchanged


@pytest.mark.parametrize("action", ["run", "retry", "stop"])
def test_permissions_rechecked_when_registering_tasks(register_login, monkeypatch, action):
    actor, _ = register_login(admin=True)
    invoke, unchanged = _arrange(monkeypatch, action)
    with db_conn() as c:
        c.execute("UPDATE users SET role='viewer' WHERE id=?", (actor["id"],))
    with pytest.raises(HTTPException) as exc:
        invoke(actor)
    assert exc.value.status_code == 403
    unchanged()


@pytest.mark.parametrize("action", ["run", "retry", "stop"])
def test_failed_audit_never_dispatches_or_cancels(register_login, monkeypatch, action):
    actor, _ = register_login(admin=True)
    invoke, unchanged = _arrange(monkeypatch, action)
    with db_conn() as c:
        c.execute(
            """CREATE TRIGGER reject_action BEFORE INSERT ON audit_logs
            WHEN NEW.action LIKE 'update_center.%'
            BEGIN SELECT RAISE(ABORT, '审计写入中断'); END"""
        )
    with pytest.raises(sqlite3.IntegrityError, match="审计写入中断"):
        invoke(actor)
    unchanged()


def test_stop_bound_to_displayed_task_and_its_signal(client, register_login, monkeypatch):
    _, admin = register_login(admin=True)
    signal = Event()
    monkeypatch.setattr(spec_service, "STOP_SWEEP", signal)
    with db_conn() as c:
        old = tasks.create_task_run(
            c, "full", "test", "2026-12-26", state="已停止", context={"workspace": 1}
        )
        active = tasks.create_task_run(c, "sweep", "test", "2026-12-27", targets=["123"])
    url = "/api/update-center/stop-sweep"
    for idx, expected in [(old, 409), (0, 422), (2**63, 422)]:
        response = client.post(url, params={"task_id": idx}, headers=admin)
        assert response.status_code == expected
        assert not signal.is_set()
    accepted = client.post(url, params={"task_id": active}, headers=admin)
    assert accepted.status_code == 200 and signal.is_set()
    with db_conn() as c:
        recorded = c.execute(
            "SELECT target_id FROM audit_logs WHERE action='update_center.stop_sweep'"
        ).fetchall()
        assert [r[0] for r in recorded] == [str(active)]


def test_delayed_stop_never_reaches_the_next_sweep(register_login, monkeypatch):
    actor, _ = register_login(admin=True)
    old = Event()
    monkeypatch.setattr(spec_service, "STOP_SWEEP", old)
    monkeypatch.setattr(spec_service, "plan", lambda *args: ["123"])
    monkeypatch.setattr(update_worker, "reload_view", lambda: None)
    observed = []

    def sweep(*args, **kwargs):
        # 模拟旧请求在审计提交后才得到调度，此时新任务已开始。
        old.set()
        observed.append(spec_service.STOP_SWEEP.is_set())
        return "已完成", "采集结束"

    monkeypatch.setattr(spec_service, "run", sweep)
    update_service.run_task("sweep", None, 8, actor)
    assert update_worker.LOCK.acquire(timeout=10)
    update_worker.LOCK.release()
    assert observed == [False]
