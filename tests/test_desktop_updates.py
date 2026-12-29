"""临时库中重放实采月榜，联网入口替换为本地样例，不启动服务或真实浏览器。"""

import json
import shutil
import sys
import time
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import start
from backend import cli
from backend.collection.sales_package import PACKAGE_SUFFIX, pack_snapshot, unpack_snapshot
from backend.core import config
from backend.core.database import db_conn
from backend.repositories import task_repository as tasks
from backend.services import auth_service, charging, desktop_updates, market_service
from backend.services import scheduler_service as scheduler
from backend.services import update_worker as worker
from backend.verification.audit import BUNDLE, load_json

pytestmark = pytest.mark.usefixtures("no_external_network")


@pytest.mark.parametrize("profile", [None, "showcase", "local", "demo", "dev"])
def test_only_implicit_launcher_enables_desktop(profile, monkeypatch):
    env = {}
    launched = []
    monkeypatch.setattr(
        start, "os", SimpleNamespace(environ=env, getenv=env.get, chdir=lambda _: None)
    )
    monkeypatch.setattr(start, "_environment", lambda _: None)
    monkeypatch.setattr(sys, "argv", ["start.py"] + (["--profile", profile] if profile else []))
    monkeypatch.setattr(cli, "execute", lambda args, **kw: launched.append(args))
    start.main()
    assert launched[0].desktop is (profile is None)
    assert launched[0].profile == (profile or "showcase")


@pytest.fixture
def desktop(isolated_local_db, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(config, "STATE_DIR", tmp_path / "runtime")
    monkeypatch.setattr(config, "PROFILE", "showcase")
    monkeypatch.setattr(config, "SHOWCASE_DB", isolated_local_db)
    monkeypatch.setattr(config, "DESKTOP_DB", isolated_local_db)
    monkeypatch.setattr(scheduler, "_last_scan", None)
    monkeypatch.setattr(charging, "refresh_charging", lambda: calls.append("charging"))
    monkeypatch.setattr(worker.sc, "run", lambda *a, **kw: calls.append("specs"))
    monkeypatch.setattr(worker.sc, "plan", lambda *a, **kw: calls.append("plan"))

    def replay(month, report):
        calls.append(month)
        return load_json(BUNDLE / f"{month}.json")

    monkeypatch.setattr(worker, "collect", replay)
    yield calls
    wait_for_worker()


def wait_for_worker():
    assert worker.LOCK.acquire(timeout=15)
    worker.LOCK.release()


def tick():
    scheduler.run_scheduler_tick()
    wait_for_worker()
    with db_conn() as conn:
        return tasks.list_recent_task_runs(conn)


def september():
    # 保留十月原件用于交叉对照，模拟仅发布至九月。
    with db_conn() as conn:
        conn.execute("UPDATE ev_snapshots SET state='对照样本' WHERE month='2026-10'")
    worker.init_update_db()
    return market_service.get_versions()["extended"]


def test_due_checks_restore_verified_month_but_never_publish_empty(desktop, seed_db, monkeypatch):
    assert september() == "2026-09"
    before = time.time()
    (job,) = tick()
    assert job["kind"] == "next" and job["trigger_source"] == "scheduled"
    assert job["state"] == "暂无数据"
    assert sorted(desktop) == ["2026-10", "2026-11", "charging"]
    assert market_service.get_versions()["extended"] == "2026-10"
    status = desktop_updates.last_check()
    assert status and status["month"] == "2026-11" and status["state"] == "暂无数据"
    assert set(status) == {"finished", "month", "state"}
    directory = config.desktop_dir()
    (path,) = directory.glob("*" + PACKAGE_SUFFIX)
    assert unpack_snapshot(path.read_bytes()) == load_json(BUNDLE / "2026-10.json")
    with db_conn() as conn:
        plan = tasks.get_scheduler_config(conn)
        assert plan["enabled"] and plan["hours"] == 24
        assert plan["next_run"] is not None
        assert before + 86400 <= plan["next_run"] <= time.time() + 86400
    # 每次启动是一个新库。不复制上一次的任务、用户或报告。
    fresh = config.get_db_file().with_name("fresh.db")
    shutil.copyfile(seed_db, fresh)
    for key in ("DB_FILE", "SHOWCASE_DB", "DESKTOP_DB"):
        monkeypatch.setattr(config, key, fresh)
    assert september() == "2026-10"
    assert desktop_updates.last_check() == status
    assert tick() == []
    with db_conn() as conn:
        assert tasks.get_scheduler_config(conn)["next_run"] == plan["next_run"]
        assert worker.next_month(conn) == "2026-11"


def test_sales_and_charging_failures_are_independent_and_do_not_leak_logs(desktop, monkeypatch):
    def fail_sales(month, report):
        desktop.append(month)
        raise TimeoutError("private detail")

    def fail_charging():
        desktop.append("charging")
        raise OSError("断网")

    monkeypatch.setattr(worker, "collect", fail_sales)
    monkeypatch.setattr(charging, "refresh_charging", fail_charging)
    with db_conn() as conn:
        desktop_updates.restore(conn)
    (failed,) = tick()
    assert failed["state"] == "失败"
    assert tick() == [failed]
    assert sorted(desktop) == ["2026-11", "charging"]
    check = desktop_updates.last_check()
    assert check and check["state"] == "失败" and check["month"] == "2026-11"
    assert "private" not in str(check)
    assert not list(config.desktop_dir().glob("*" + PACKAGE_SUFFIX))
    assert market_service.get_versions()["extended"] == "2026-10"
    with db_conn() as conn:
        conn.execute("UPDATE ev_config SET next_run=1")
    assert len(tick()) == 2
    assert desktop.count("charging") == desktop.count("2026-11") == 2


def test_pause_during_check_survives_restart_and_offline_never_connects(desktop, monkeypatch):
    admin = auth_service.initialize_admin("desktop_admin", "TestPass123")
    started, resume = Event(), Event()

    def pending(month, report):
        started.set()
        assert resume.wait(10)
        return load_json(BUNDLE / f"{month}.json")

    with db_conn() as conn:
        desktop_updates.restore(conn)
    monkeypatch.setattr(worker, "collect", pending)
    try:
        scheduler.run_scheduler_tick()
        assert started.wait(5)
        scheduler.update_schedule({"enabled": False, "hours": 48, "update_mode": "offline"}, admin)
    finally:
        resume.set()
        wait_for_worker()
    with db_conn() as conn:
        desktop_updates.restore(conn)
        cfg = tasks.get_scheduler_config(conn)
        assert not cfg["enabled"] and cfg["hours"] == 48 and cfg["update_mode"] == "offline"
        conn.execute("UPDATE ev_config SET next_run=1")
    assert len(tick()) == 1
    scheduler.update_schedule({"enabled": True, "hours": 72}, admin)
    with db_conn() as conn:
        desktop_updates.restore(conn)
        assert tasks.get_scheduler_config(conn)["hours"] == 72
        conn.execute("UPDATE ev_config SET next_run=1")
    assert tick()[0]["kind"] == "offline"
    assert desktop == ["charging"]
    assert "desktop_admin" not in (config.desktop_dir() / "plan.json").read_text()


def test_corrupt_cache_fails_closed_without_overwriting_prior_months(desktop):
    directory = config.desktop_dir()
    directory.mkdir(parents=True)
    (directory / "plan.json").write_text("{}")
    (directory / "sales-check.json").write_text('{"state":"invalid"}')
    package = json.loads(pack_snapshot(load_json(BUNDLE / "2026-10.json")))
    package["snapshot"]["rows"][0][3] = 0
    (directory / ("2026-10" + PACKAGE_SUFFIX)).write_text(json.dumps(package))
    assert september() == "2026-09"
    assert tick() == [] and desktop == []
    assert desktop_updates.last_check() is None
    with db_conn() as conn:
        assert not tasks.get_scheduler_config(conn)["enabled"]
        assert worker.next_month(conn) == "2026-10"


def test_plan_save_failure_rolls_back_and_explicit_showcase_ignores_cache(desktop, monkeypatch):
    admin = auth_service.initialize_admin("desktop_admin", "TestPass123")
    with db_conn() as conn:
        desktop_updates.restore(conn)
        before = tasks.get_scheduler_config(conn)
    config.desktop_dir().mkdir(parents=True)
    (config.desktop_dir() / "plan.json").mkdir()
    with pytest.raises(HTTPException) as error:
        scheduler.update_schedule({"enabled": False, "hours": 48}, admin)
    assert error.value.status_code == 503
    with db_conn() as conn:
        assert tasks.get_scheduler_config(conn) == before
    desktop_updates.record_check("2026-11", "暂无数据")
    assert desktop_updates.last_check()
    monkeypatch.setattr(config, "DESKTOP_DB", None)
    assert config.is_showcase() and not config.is_desktop()
    assert desktop_updates.last_check() is None
