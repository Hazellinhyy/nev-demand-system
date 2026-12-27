"""隔离库复现实采后状态不一致、快照隔离和短暂写入冲突。"""

import json
import sqlite3
from contextlib import nullcontext

import pytest
from fastapi import HTTPException

from backend.core.database import db_conn
from backend.repositories import spec_repository
from backend.repositories import task_repository as tasks
from backend.services import market_service as market
from backend.services import spec_service as specs
from backend.services import update_service
from backend.services import update_worker as worker
from backend.verification.audit import BUNDLE, load_json

pytestmark = pytest.mark.usefixtures("isolated_local_db")


def execute(kind, *, cutoff="2026-11", sid=None, parent=None):
    with db_conn() as conn:
        run = tasks.create_task_run(
            conn,
            kind,
            "验收",
            worker.now(),
            sid=sid,
            targets=[sid] if sid else None,
            parent_task_id=parent,
            context={"sales_cutoff": cutoff},
        )
    assert worker.LOCK.acquire(blocking=False)
    worker.execute(run, kind, "验收", sid)
    assert not worker.LOCK.locked()
    with db_conn() as conn:
        return tasks.require_task_run(conn, run)


def september():
    with db_conn() as conn:
        conn.execute("UPDATE ev_snapshots SET state='对照样本' WHERE month='2026-10'")
    worker.reload_view()
    assert market.get_versions()["extended"] == "2026-09"


def test_history_download_uses_published_market_snapshot():
    september()
    # 模拟快照已提交，市场视图尚未发布或刷新失败。
    with db_conn() as conn:
        conn.execute("UPDATE ev_snapshots SET state='已入库' WHERE month='2026-10'")
    for nev_only in (True, False):
        with pytest.raises(HTTPException) as exc:
            update_service.history_csv(nev_only)
        assert exc.value.status_code == 409
    worker.reload_view()
    for nev_only in (True, False):
        assert b"2026-10" in update_service.history_csv(nev_only)


def test_published_history_cannot_skip_months():
    initial = market.EXTENDED
    with db_conn() as conn:
        conn.execute("UPDATE ev_snapshots SET state='对照样本' WHERE month='2026-09'")
    with pytest.raises(ValueError, match="月份不连续"):
        worker.reload_view()
    assert market.EXTENDED is initial


@pytest.mark.parametrize("cutoff", ["2026-11", "2026-12"])
def test_sales_refresh_retry_before_cutoff_or_unpublished(monkeypatch, cutoff):
    september()
    calls = []

    def collect(month, callback):
        calls.append(month)
        return load_json(BUNDLE / f"{month}.json")

    def fail():
        raise RuntimeError("刷新异常")

    monkeypatch.setattr(worker, "collect", collect)
    with monkeypatch.context() as patch:
        patch.setattr(worker, "reload_view", fail)
        original = execute("next", cutoff=cutoff)
    assert original.state == "失败" and original.can_retry
    assert market.get_versions()["extended"] == "2026-09"
    # 快照已提交，重试应先修复内存视图，再处理“已是最新”或空榜。
    worker.start("next", "验收", parent_task_id=original.id)
    assert worker.LOCK.acquire(timeout=20)
    worker.LOCK.release()
    assert market.get_versions()["extended"] == "2026-10"
    assert original.error_detail is not None
    assert "已入库" in original.error_detail and "刷新失败" in original.error_detail
    with db_conn() as conn:
        child = tasks.list_recent_task_runs(conn, 1)[0]
        assert child["parent_task_id"] == original.id
        assert child["state"] == ("已是最新" if cutoff == "2026-11" else "暂无数据")
        assert isinstance(child["message"], str) and "恢复" in child["message"]
        (row,) = conn.execute(
            "SELECT task_id FROM ev_snapshots WHERE state='已入库' AND month='2026-10'"
        ).fetchall()
        assert row["task_id"] == original.id
    assert calls == (["2026-10"] if cutoff == "2026-11" else ["2026-10", "2026-11"])


def test_sales_partial_failure_preserves_committed_count(monkeypatch):
    september()

    def collect(month, callback):
        if month == "2026-11":
            raise TimeoutError("读取超时")
        return load_json(BUNDLE / f"{month}.json")

    monkeypatch.setattr(worker, "collect", collect)
    task = execute("next", cutoff="2026-12")
    assert task.state == "部分失败" and task.can_retry
    assert task.error_detail is not None
    assert "629" in task.error_detail and "2026-11" in task.error_detail
    assert market.get_versions()["extended"] == "2026-10"


def test_incomplete_specs_are_not_skipped_on_retry(monkeypatch):
    # 实采页中部分配置未通过身份核验。重试时即使页面不变也不能当作全部成功。
    with db_conn() as conn:
        row = conn.execute(
            "SELECT body,sid FROM ah_pages WHERE status='部分入库' LIMIT 1"
        ).fetchone()
        capture = json.loads(row["body"])
        sid = row["sid"]
        previous = conn.execute("SELECT COUNT(*) FROM ah_pages").fetchone()[0]
    calls = []

    def fetch(page, target):
        calls.append(target)
        return capture

    monkeypatch.setattr(specs.ah, "session", lambda: nullcontext(None))
    monkeypatch.setattr(specs.ah, "fetch", fetch)
    monkeypatch.setattr(worker, "reload_view", lambda: None)
    first = execute("specs", sid=sid)
    assert first.error_detail is not None
    assert first.state == "部分失败" and "部分入库" in first.error_detail
    assert sid in first.error_detail
    assert first.completed == [] and first.can_retry
    worker.start("specs", "验收", sid, parent_task_id=first.id)
    assert worker.LOCK.acquire(timeout=20)
    worker.LOCK.release()
    with db_conn() as conn:
        retry = tasks.list_recent_task_runs(conn, 1)[0]
        assert retry["state"] == "部分失败" and retry["completed"] == []
        assert calls == [sid, sid]
        assert conn.execute("SELECT COUNT(*) FROM ah_pages").fetchone()[0] == previous


def test_new_isolated_spec_page_records_evidence_but_no_completed_target(monkeypatch):
    with db_conn() as conn:
        row = conn.execute("SELECT body,sid FROM ah_pages WHERE status='已入库' LIMIT 1").fetchone()
        capture, sid = json.loads(row["body"]), row["sid"]
        previous = spec_repository.active_count(conn)
    # 实采快照不改动，模拟全页身份核验失败。
    monkeypatch.setattr(specs.ah, "session", lambda: nullcontext(None))
    monkeypatch.setattr(specs.ah, "fetch", lambda page, target: capture)
    monkeypatch.setattr(spec_repository, "latest_page", lambda *args: None)
    monkeypatch.setattr(specs, "classify", lambda row: ("身份冲突", None, None))
    monkeypatch.setattr(worker, "reload_view", lambda: None)
    record = execute("specs", sid=sid)
    assert record.state == "异常隔离" and record.can_retry
    assert record.error_detail is not None
    assert record.completed == [] and sid in record.error_detail
    with db_conn() as conn:
        (page,) = spec_repository.pages_for_task(conn, record.id)
        assert page["status"] == "异常隔离" and page["sid"] == sid
        assert spec_repository.active_count(conn) == previous


def test_transient_terminal_write_conflict_does_not_rerun_collection(monkeypatch):
    calls = []
    attempts = []
    finish = worker.finish_task_run

    def once(*args, **kwargs):
        attempts.append(args[1])
        if len(attempts) == 1:
            raise sqlite3.OperationalError("database is locked")
        finish(*args, **kwargs)

    def job(*args):
        calls.append(args[0])
        return "暂无数据", "未发布"

    monkeypatch.setattr(worker, "finish_task_run", once)
    monkeypatch.setattr(worker, "sales_job", job)
    record = execute("next")
    assert record.state == "暂无数据" and record.finished
    assert calls == [record.id]
    assert attempts == calls * 2


@pytest.mark.parametrize("message,tries", [("disk I/O error", 1), ("database is locked", 2)])
def test_persistent_finish_failure_is_visible_and_releases_lock(monkeypatch, message, tries):
    attempts = []

    def fail(*args, **kwargs):
        attempts.append(args[1])
        raise sqlite3.OperationalError(message)

    monkeypatch.setattr(worker, "finish_task_run", fail)
    monkeypatch.setattr(worker, "sales_job", lambda *args: ("暂无数据", "未发布"))
    with pytest.raises(sqlite3.OperationalError, match=message):
        execute("next")
    assert len(attempts) == tries
    assert not worker.LOCK.locked()
