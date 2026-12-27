"""调度器退出时模拟慢设备、登记中的事务及尚在运行的更新线程。"""

from threading import Event, Lock, current_thread

import pytest

from backend.core.database import db_conn
from backend.repositories import task_repository as tasks
from backend.services import offline_sales
from backend.services import scheduler_service as scheduler
from backend.services import update_worker as worker

pytestmark = pytest.mark.usefixtures("isolated_local_db", "no_external_network")


@pytest.fixture
def scheduled(monkeypatch):
    monkeypatch.setattr(scheduler, "_worker", None)
    monkeypatch.setattr(scheduler, "_halt", Event())
    monkeypatch.setattr(scheduler, "_tick_lock", Lock())
    monkeypatch.setattr(scheduler, "_last_scan", None)
    monkeypatch.setattr(worker.sc, "STOP_SWEEP", Event())
    with db_conn() as conn:
        tasks.update_scheduler_config(conn, True, 24, 1, "offline")
    try:
        yield
    finally:
        scheduler.stop_scheduler_worker()
        assert worker.LOCK.acquire(timeout=5)
        worker.LOCK.release()


def test_restart_during_slow_inbox_scan_does_not_revive_old_tick(scheduled, monkeypatch):
    scanning = Event()
    resume = Event()
    launched = Event()
    launches = []

    def slow_inbox():
        if not scanning.is_set():
            scanning.set()
            assert resume.wait(10)
        return ()

    def launch(*args, **kwargs):
        launches.append(current_thread())
        launched.set()

    monkeypatch.setattr(scheduler, "inbox_signature", slow_inbox)
    monkeypatch.setattr(worker, "start", launch)
    scheduler.start_scheduler_worker()
    old = scheduler._worker
    assert old is not None
    try:
        assert scanning.wait(5)
        with monkeypatch.context() as patch:
            # 模拟设备未响应，停止等待超时。无需真的等待两秒。
            patch.setattr(old, "join", lambda timeout: None)
            scheduler.stop_scheduler_worker()
        scheduler.start_scheduler_worker()
        current = scheduler._worker
        assert launched.wait(5)
    finally:
        resume.set()
        old.join(timeout=5)
    assert not old.is_alive()
    assert launches == [current]
    assert current is not None and current is not old and current.is_alive()


def test_stop_during_registration_rolls_back_without_using_period(scheduled, monkeypatch):
    register = worker._register
    registered = Event()
    calls = []

    def stop(*args):
        idx = register(*args)
        with scheduler._lifecycle:
            scheduler._halt.set()
        registered.set()
        return idx

    def publish(*args, **kwargs):
        calls.append(args)
        return "无变化", "无新包"

    monkeypatch.setattr(worker, "_register", stop)
    monkeypatch.setattr(offline_sales, "publish_pending", publish)
    scheduler.start_scheduler_worker()
    assert registered.wait(5)
    scheduler.stop_scheduler_worker()
    assert worker.LOCK.acquire(timeout=5)
    worker.LOCK.release()
    with db_conn() as conn:
        assert tasks.get_scheduler_config(conn)["next_run"] == 1
        assert tasks.list_recent_task_runs(conn) == []
    assert not calls


def test_reinitialize_while_existing_task_is_alive(monkeypatch):
    started = Event()
    resume = Event()

    def publish(*args, **kwargs):
        started.set()
        assert resume.wait(15)
        return "无变化", "无新包"

    monkeypatch.setattr(offline_sales, "publish_pending", publish)
    monkeypatch.setattr(worker, "reload_view", lambda: None)
    started_task = worker.start("offline", "验收")
    assert started_task is not None
    task_id = started_task["id"]
    try:
        assert started.wait(5)
        worker.init_update_db()
        with db_conn() as conn:
            task = tasks.get_task_run_by_id(conn, task_id)
            assert task is not None and task["state"] == "运行中" and not task["can_retry"]
    finally:
        resume.set()
        assert worker.LOCK.acquire(timeout=5)
        worker.LOCK.release()
    with db_conn() as conn:
        assert tasks.require_task_run(conn, task_id).state == "无变化"
