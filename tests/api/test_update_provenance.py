"""从真实凭据复核离线导入和更新状态。全部改动限独立测试库或临时目录。"""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from backend.collection.sales_package import pack_snapshot
from backend.core.database import db_conn
from backend.repositories import task_repository
from backend.services import market_service, scheduler_service, update_worker
from backend.verification.audit import BUNDLE, load_json, verify_snapshot

ROOT = "/api/update-center"


def test_snapshot_times_and_no_sales_for_incomplete_month(client, register_login):
    _, admin = register_login(admin=True)
    summary = client.get(ROOT + "/summary", headers=admin).json()
    october = next(s for s in summary["snapshots"] if s["month"] == "2026-10")
    november = next(s for s in summary["snapshots"] if s["month"] == "2026-11")
    assert october["observed_at"] == load_json(BUNDLE / "2026-10.json")["finished"]
    assert october["observed_at"] != october["created"]
    assert october["sales"] == 1_647_263
    assert november["sales"] is None and november["state"] == "暂无数据"
    with db_conn() as conn:
        idx = update_worker.add_snapshot(
            conn,
            {**load_json(BUNDLE / "2026-10.json"), "complete": False, "error": "采集中断"},
            "测试",
        )
    summary = client.get(ROOT + "/summary", headers=admin).json()
    partial = next(s for s in summary["snapshots"] if s["id"] == idx)
    assert partial["sales"] is None and partial["state"] == "失败"
    for entry in (november, partial):
        url = f"{ROOT}/snapshots/{entry['id']}"
        assert client.get(url + "?fmt=csv", headers=admin).status_code == 409
        assert client.get(url + "?fmt=package", headers=admin).status_code == 409
        assert client.get(url + "?fmt=json", headers=admin).json()["complete"] is False


def test_month_mismatch_blocks_sales_export_but_preserves_original(client, register_login):
    _, admin = register_login(admin=True)
    snap = load_json(BUNDLE / "2026-10.json")
    with db_conn() as conn:
        idx = update_worker.add_snapshot(conn, snap, "测试", verification=True)
        conn.execute("UPDATE ev_snapshots SET month='2026-09' WHERE id=?", (idx,))
    summary = client.get(ROOT + "/summary", headers=admin).json()
    entry = next(s for s in summary["snapshots"] if s["id"] == idx)
    assert entry["month"] == "2026-09" and not entry["complete"]
    assert entry["sales"] is None and entry["sha256"] is None and entry["error"]
    url = f"{ROOT}/snapshots/{idx}"
    assert client.get(url + "?fmt=json", headers=admin).json() == snap
    for fmt in ("package", "csv"):
        assert client.get(url + "?fmt=" + fmt, headers=admin).status_code == 409
    assert client.get(url + "?fmt=xlsx", headers=admin).status_code == 400


def test_legacy_package_cannot_substitute_otherwise_plausible_capture_time():
    snap = load_json(BUNDLE / "2026-10.json")
    snap["started"] = "2026-11-01T00:00:01+08:00"
    with pytest.raises(ValueError, match="原件"):
        pack_snapshot(snap)


@pytest.mark.parametrize("field", ["future", "inverted", "page", "request", "unaware", "missing"])
def test_valid_sales_hash_does_not_excuse_impossible_capture_times(field):
    snap = load_json(BUNDLE / "2026-10.json")
    if field == "future":
        snap["finished"] = "2099-01-01T00:00:00+08:00"
    elif field == "inverted":
        snap["finished"] = snap["started"]
    elif field == "page":
        snap["pages"][0]["at"] = snap["finished"]
    elif field == "request":
        snap["requests"][0]["time"] = snap["finished"]
    elif field == "missing":
        del snap["started"], snap["finished"]
    else:
        snap["pages"][0]["at"] = "2026-12-21T16:31:08"
    result = verify_snapshot(snap, snap["month"])
    assert result["status"] == "failed" and result["sales"] is None
    with pytest.raises(ValueError):
        pack_snapshot(snap)


def test_inconsistent_empty_month_record_does_not_pass_as_unpublished(monkeypatch):
    snap = load_json(BUNDLE / "2026-11.json")
    snap["http"] = 503
    monkeypatch.setattr(update_worker, "collect", lambda *_: snap)
    with db_conn() as c:
        idx = c.execute("INSERT INTO ev_runs(state) VALUES('运行中')").lastrowid
    state, _ = update_worker.sales_job(idx, "next", "检查")
    assert state == "失败"
    with db_conn() as c:
        assert (
            c.execute("SELECT state FROM ev_snapshots WHERE task_id=?", (idx,)).fetchone()[0]
            == "失败"
        )
    assert market_service.get_versions()["extended"] == "2026-10"


def test_offline_failure_reaches_quality_and_version_history(client, register_login):
    from backend.services.offline_sales import inbox

    _, admin = register_login(admin=True)
    before = market_service.EXTENDED.version_digest
    (inbox() / "incomplete.nev-sales.json").write_bytes(b"{}")
    submitted = client.post(ROOT + "/run/offline", headers=admin)
    assert submitted.status_code == 200
    assert update_worker.LOCK.acquire(timeout=10)
    update_worker.LOCK.release()
    with db_conn() as conn:
        task = task_repository.get_task_run_by_id(conn, submitted.json()["id"])
    assert task is not None
    assert task["state"] == "异常隔离"
    versions = client.get("/api/admin/data-versions", headers=admin).json()
    assert versions["last_task"] == {
        "kind": "offline",
        "state": "异常隔离",
        "finished": task["finished"],
    }
    assert client.get("/api/data-quality").json()["last_update_failed"] is True
    assert market_service.EXTENDED.version_digest == before


def test_schedule_and_audit_are_atomic(monkeypatch, register_login):
    actor, _ = register_login(admin=True)
    with db_conn() as c:
        before = task_repository.get_scheduler_config(c)

    def broken_log(**kwargs):
        raise RuntimeError("审计写入中断")

    monkeypatch.setattr(scheduler_service, "record_audit_log", broken_log)
    with pytest.raises(RuntimeError, match="审计写入中断"):
        scheduler_service.update_schedule(
            {"enabled": True, "hours": 48, "update_mode": "offline"},
            actor,
        )
    with db_conn() as c:
        assert task_repository.get_scheduler_config(c) == before


def test_offline_upload_not_published_when_audit_fails(client, register_login, monkeypatch):
    from backend.services import offline_sales, update_service

    _, admin = register_login(admin=True)
    directory = offline_sales.inbox()
    content = pack_snapshot(load_json(BUNDLE / "2026-10.json"))

    def refuse(**kwargs):
        assert not list(directory.glob("*.nev-sales.json"))
        raise RuntimeError("审计不可用")

    def upload():
        return client.post(
            ROOT + "/offline-packages", headers=admin, files={"file": ("month.json", content)}
        )

    with monkeypatch.context() as patch:
        patch.setattr(update_service, "record_audit_log", refuse)
        assert upload().status_code == 500
    assert list(directory.iterdir()) == []
    assert upload().json()["created"]
    assert not upload().json()["created"]
    with db_conn() as conn:
        assert [
            row[0]
            for row in conn.execute(
                "SELECT result FROM audit_logs WHERE action='update_center.stage_package' ORDER BY id"
            )
        ] == ["staged", "duplicate"]


def test_rolled_back_upload_is_invisible_to_inbox_scan(register_login, monkeypatch):
    from backend.services import offline_sales, update_service

    actor, _ = register_login(admin=True)
    content = pack_snapshot(load_json(BUNDLE / "2026-10.json"))
    scanning, finished = Event(), Event()
    observed = []

    def scan():
        scanning.set()
        observed.append(offline_sales.inbox_signature())
        finished.set()

    with ThreadPoolExecutor(max_workers=1) as pool, monkeypatch.context() as patch:
        conn = db_conn()

        def fail_commit(self):
            assert self is conn
            pool.submit(scan)
            assert scanning.wait(5)
            # 若扫描器未和上传串行，则可在回滚前读到本次未提交的月包。
            finished.wait(0.3)
            raise sqlite3.OperationalError("模拟审计提交失败")

        patch.setattr(update_service, "db_conn", lambda: conn)
        patch.setattr(type(conn), "commit", fail_commit)
        with pytest.raises(sqlite3.OperationalError, match="模拟审计提交失败"):
            update_service.stage_sales_package(content, actor)

    assert observed == [()]
    assert list(offline_sales.inbox().iterdir()) == []
    with db_conn() as check:
        assert not check.execute(
            "SELECT 1 FROM audit_logs WHERE action='update_center.stage_package'"
        ).fetchone()
