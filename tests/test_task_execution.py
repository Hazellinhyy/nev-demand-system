"""在隔离库复现启动失败、定时并发和中断后恢复。"""

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from backend.core.database import db_conn
from backend.repositories import task_repository as tasks
from backend.services import scheduler_service as scheduler
from backend.services import update_worker as update_center

pytestmark = pytest.mark.usefixtures("isolated_local_db")


def due_schedule():
    with db_conn() as conn:
        tasks.update_scheduler_config(conn, True, 24, 1)


def schedule():
    with db_conn() as conn:
        return tasks.get_scheduler_config(conn)


def test_task_foreign_keys_reject_unknown_ids():
    with db_conn() as conn:
        for table in ("ev_snapshots", "ah_pages"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(f"INSERT INTO {table}(task_id) VALUES(-1)")


@pytest.mark.parametrize("create_fails", [True, False])
def test_task_thread_failure_does_not_skip_a_period(monkeypatch, create_fails):
    due_schedule()
    clock = SimpleNamespace(time=lambda: 1000)
    monkeypatch.setattr(scheduler, "time", clock)
    monkeypatch.setattr(update_center, "time", clock)
    threads = update_center.threading

    def fail():
        raise RuntimeError("thread failed")

    def thread(**kwargs):
        if create_fails:
            fail()
        return SimpleNamespace(start=fail)

    monkeypatch.setattr(update_center, "threading", SimpleNamespace(Thread=thread))
    with pytest.raises(RuntimeError, match="thread failed"):
        scheduler.run_scheduler_tick()
    assert schedule()["next_run"] == 1
    assert not update_center.LOCK.locked()
    with db_conn() as conn:
        (task,) = tasks.list_recent_task_runs(conn)
    assert task["state"] == "失败" and task["finished"] and task["can_retry"]
    assert isinstance(task["error_detail"], str) and "thread failed" in task["error_detail"]
    assert task["params"] == {"kind": "both", "sid": None, "limit": 8}

    starts = []
    start = update_center.start

    def launch(*args, **kwargs):
        starts.append(args)
        return start(*args, **kwargs)

    clock.time = lambda: 1060
    monkeypatch.setattr(update_center, "threading", threads)
    monkeypatch.setattr(update_center, "start", launch)
    monkeypatch.setattr(update_center, "sales_job", lambda *args: ("失败", "网页未更新"))
    monkeypatch.setattr(update_center.sc, "run", lambda *a, **kw: ("失败", "来源异常"))
    monkeypatch.setattr(update_center, "reload_view", lambda: None)
    scheduler.run_scheduler_tick()
    assert update_center.LOCK.acquire(timeout=5)
    update_center.LOCK.release()
    scheduler.run_scheduler_tick()
    assert starts == [("both", "定时任务")]
    assert schedule()["next_run"] == 1060 + 24 * 3600
    with db_conn() as conn:
        latest, first = tasks.list_recent_task_runs(conn)
    assert latest["state"] == "失败" and latest["trigger_source"] == "scheduled"
    assert first["id"] == task["id"]


def test_failure_to_start_scheduler_leaves_no_unjoinable_thread(monkeypatch):
    def fail():
        raise RuntimeError("no worker")

    thread = SimpleNamespace(Thread=lambda **kwargs: SimpleNamespace(start=fail))
    monkeypatch.setattr(scheduler, "threading", thread)
    monkeypatch.setattr(scheduler, "_worker", None)
    with pytest.raises(RuntimeError, match="no worker"):
        scheduler.start_scheduler_worker()
    assert scheduler._worker is None


def test_manual_task_wins_lock_after_due_check(monkeypatch):
    due_schedule()
    start = update_center.start
    attempted = []

    def racing_start(*args, **kwargs):
        attempted.append(args)
        with update_center.LOCK:
            start(*args, **kwargs)

    monkeypatch.setattr(update_center, "start", racing_start)
    scheduler.run_scheduler_tick()
    assert attempted == [("both", "定时任务")]
    assert schedule()["next_run"] == 1
    with db_conn() as conn:
        assert tasks.list_recent_task_runs(conn) == []


@pytest.mark.parametrize("enabled,hours,due", [(True, 48, 123), (False, 24, 1), (True, 24, 1)])
def test_concurrent_ticks_and_schedule_change_during_launch(monkeypatch, enabled, hours, due):
    due_schedule()
    entered, release = threading.Event(), threading.Event()
    calls = []
    start = update_center.start

    def launch(*args, **kwargs):
        calls.append(args)
        entered.set()
        assert release.wait(5)
        return start(*args, **kwargs)

    monkeypatch.setattr(update_center, "execute", lambda *args: pytest.fail("不应启动采集"))

    monkeypatch.setattr(update_center, "start", launch)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(scheduler.run_scheduler_tick)
        try:
            assert entered.wait(5)
            assert schedule()["next_run"] == 1
            scheduler.run_scheduler_tick()
            with db_conn() as conn:
                tasks.update_scheduler_config(conn, enabled, hours, due)
        finally:
            release.set()
        first.result(timeout=5)
    assert calls == [("both", "定时任务")]
    assert schedule()["next_run"] == due
    assert schedule()["enabled"] == enabled
    assert not update_center.LOCK.locked()
    with db_conn() as conn:
        assert not tasks.list_recent_task_runs(conn)


def test_restart_recovers_original_parameters_and_interrupt_is_retryable(monkeypatch):
    with db_conn() as conn:
        interrupted = tasks.create_task_run(
            conn, "sweep", "test", "2026-01-01", limit=37, targets=["123"]
        )
    update_center.init_update_db()
    with db_conn() as conn:
        old = tasks.get_task_run_by_id(conn, interrupted)
        idx = tasks.create_task_run(conn, "verify", "test", "2026-01-02")
    assert old is not None and old["state"] == "中断" and old["can_retry"] and old["can_resume"]
    assert old["params"] == {"kind": "sweep", "sid": None, "limit": 37}

    def interrupt(*args):
        raise SystemExit

    monkeypatch.setattr(update_center, "sales_job", interrupt)
    assert update_center.LOCK.acquire(blocking=False)
    with pytest.raises(SystemExit):
        update_center.execute(idx, "verify", "test")
    assert not update_center.LOCK.locked()
    with db_conn() as conn:
        task = tasks.get_task_run_by_id(conn, idx)
    assert task is not None and task["state"] == "中断" and task["can_retry"]
    assert isinstance(task["error_detail"], str)
    assert task["finished"] and "SystemExit" in task["error_detail"]


@pytest.mark.parametrize("point", ["create_task_run", "advance_started_schedule"])
def test_registration_or_confirmation_failure_prevents_collection(monkeypatch, point, caplog):
    due_schedule()
    calls = []

    def fail(*args, **kwargs):
        raise RuntimeError(point)

    monkeypatch.setattr(update_center, "execute", lambda *args: calls.append(args))
    monkeypatch.setattr(update_center, point, fail)
    with pytest.raises(RuntimeError, match=point):
        scheduler.run_scheduler_tick()
    assert not calls and not update_center.LOCK.locked()
    assert point in caplog.text
    assert schedule()["next_run"] == 1
    with db_conn() as conn:
        assert not conn.execute("SELECT id FROM ev_runs WHERE state='运行中'").fetchall()


def test_duplicate_scheduler_start_and_stop(monkeypatch):
    from backend.services import spec_service as spec_center

    entered = threading.Event()
    monkeypatch.setattr(spec_center, "STOP_SWEEP", threading.Event())
    monkeypatch.setattr(scheduler, "_halt", threading.Event())
    monkeypatch.setattr(scheduler, "_worker", None)
    monkeypatch.setattr(scheduler, "run_scheduler_tick", lambda halt: entered.set())
    for _ in range(2):
        entered.clear()
        scheduler.start_scheduler_worker()
        try:
            assert entered.wait(5)
            first = scheduler._worker
            assert first is not None
            scheduler.start_scheduler_worker()
            assert first is scheduler._worker and first.is_alive()
        finally:
            scheduler.stop_scheduler_worker()
            scheduler.stop_scheduler_worker()
        assert scheduler._worker is None and not first.is_alive()
