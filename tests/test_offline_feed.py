"""在隔离库重放跨机投递、缺月、拔盘、文件复制中断及无网更新。"""

import errno
import hashlib
import time
from pathlib import Path

import pytest

from backend.collection.sales_package import PACKAGE_SUFFIX, pack_snapshot, read_package
from backend.core.database import db_conn
from backend.repositories import task_repository as tasks
from backend.services import market_service as market
from backend.services import offline_sales as offline
from backend.services import scheduler_service as scheduler
from backend.services import update_worker as worker
from backend.verification.audit import BUNDLE, load_json
from scripts.capture.sales_month import main


@pytest.fixture
def media(isolated_local_db, tmp_path, monkeypatch):
    target = tmp_path / "外部目录"
    monkeypatch.setenv(offline.FEED_DIR, str(target))
    monkeypatch.setattr(scheduler, "_last_scan", None)
    monkeypatch.setattr(worker, "sales_job", lambda *_: pytest.fail("本轮不能进行联网销量采集"))
    monkeypatch.setattr(worker.sc, "run", lambda *a, **kw: pytest.fail("本轮不能进行联网配置采集"))
    return target


def deliver(directory, month="2026-10"):
    args = [month, "--pack", str(BUNDLE / f"{month}.json"), "--deliver-to", str(directory)]
    assert main(args) == 0
    return next(directory.glob(f"{month}-*{PACKAGE_SUFFIX}"))


def schedule(mode, due=False, first="2026-10"):
    next_run = 1 if due else time.time() + 86400
    with db_conn() as conn:
        conn.execute(
            "UPDATE ev_snapshots SET state='对照样本' WHERE month>=? AND state='已入库'", (first,)
        )
        tasks.update_scheduler_config(conn, True, 24, next_run, mode)
    worker.reload_view()
    return next_run


def tick():
    scheduler.run_scheduler_tick()
    assert worker.LOCK.acquire(timeout=20)
    worker.LOCK.release()
    with db_conn() as conn:
        return tasks.list_recent_task_runs(conn), tasks.get_scheduler_config(conn)["next_run"]


@pytest.mark.parametrize("mode", ["auto", "offline"])
def test_read_only_attach_partial_copy_and_reconnect(media, mode):
    next_run = schedule(mode)
    assert offline.inventory()["feed"]["state"] == "missing" and not media.exists()
    assert not tick()[0] and not media.exists()
    media.mkdir()
    partial = media / "copy.part"
    raw = pack_snapshot(load_json(BUNDLE / "2026-10.json"))
    partial.write_bytes(raw[:100])
    assert not tick()[0]
    # 即便系统复制程序提前暴露成品名，也不会把半个文件发布或每分钟重复建任务。
    finished = partial.rename(media / f"October{PACKAGE_SUFFIX}")
    tasks1, _ = tick()
    assert len(tasks1) == 1 and tasks1[0]["state"] == "异常隔离"
    assert len(tick()[0]) == 1 and market.get_versions()["extended"] == "2026-09"
    unplugged = media.rename(media.with_name("已拔出"))
    assert offline.inventory()["feed"]["state"] == "missing"
    assert len(tick()[0]) == 1 and not media.exists()
    delivered = deliver(unplugged)
    assert not list(unplugged.glob("*.part"))
    assert deliver(unplugged) == delivered
    assert len(list(unplugged.glob("*" + PACKAGE_SUFFIX))) == 2
    (unplugged / finished.name).unlink()
    sent = read_package(delivered)
    assert sent == raw
    unplugged.rename(media)
    assert offline.inventory()["feed"]["file_count"] == 1
    assert not offline.inventory()["file_count"]
    ready, next_after = tick()
    assert len(ready) == 2 and next_after == next_run
    assert ready[0]["state"] == "已入库" and ready[0]["kind"] == "offline"
    context = ready[0]["context"]
    assert isinstance(context, dict) and context["inbox_changed"] and context["update_mode"] == mode
    assert market.get_versions()["extended"] == "2026-10"
    assert (media / delivered.name).read_bytes() == sent
    assert len(tick()[0]) == 2
    with db_conn() as conn:
        row = conn.execute(
            "SELECT origin, task_id FROM ev_snapshots WHERE month='2026-10' AND state='已入库'"
        ).fetchone()
        assert "外部目录" in row["origin"] and row["origin"].endswith(
            hashlib.sha256(sent).hexdigest()
        )
        assert row["task_id"] == ready[0]["id"]


def test_auto_due_preserves_network_cycle_without_undoing_local_success(media, monkeypatch):
    due = schedule("auto", due=True)
    media.mkdir()
    deliver(media)
    (local,), remains = tick()
    assert local["kind"] == "offline" and local["state"] == "已入库" and remains == due
    before = market.EXTENDED.version_digest
    attempted = []

    def down(name):
        def call(*a, **kw):
            attempted.append(name)
            return "失败", "测试无网络"

        return call

    monkeypatch.setattr(worker, "sales_job", down("销量"))
    monkeypatch.setattr(worker.sc, "run", down("配置"))
    (network, prior), advanced = tick()
    assert advanced is not None and advanced > due and attempted == ["销量", "配置"]
    assert network["kind"] == "both" and network["state"] == "失败"
    assert prior["id"] == local["id"] and prior["state"] == "已入库"
    assert len(tick()[0]) == 2
    assert (
        market.EXTENDED.version_digest == before and market.get_versions()["extended"] == "2026-10"
    )


def test_mixed_batches_wait_for_missing_month_and_deduplicate(media):
    schedule("offline", first="2026-06")
    media.mkdir()
    deliver(media, "2026-07")
    (failed,), _ = tick()
    assert isinstance(failed["error_detail"], str) and "缺少 2026-06" in failed["error_detail"]
    assert market.get_versions()["extended"] == "2026-05"
    offline.stage_package(pack_snapshot(load_json(BUNDLE / "2026-06.json")))
    offline.stage_package(pack_snapshot(load_json(BUNDLE / "2026-07.json")))
    (added, _), _ = tick()
    assert isinstance(added["result_summary"], str)
    assert added["state"] == "已入库" and "1208" in added["result_summary"]
    assert market.get_versions()["extended"] == "2026-07"
    with db_conn() as conn:
        assert (
            conn.execute("SELECT count(*) FROM ev_snapshots WHERE state='已入库'").fetchone()[0]
            == 2
        )


@pytest.mark.parametrize("keep_local", [True, False])
def test_refresh_retry_without_media_does_not_reimport(media, monkeypatch, keep_local):
    schedule("auto")
    if keep_local:
        offline.stage_package(pack_snapshot(load_json(BUNDLE / "2026-06.json")))
    media.mkdir()
    deliver(media)

    def fail():
        raise RuntimeError("刷新中断")

    with monkeypatch.context() as patch:
        patch.setattr(offline.publication, "reload_view", fail)
        (failed,), _ = tick()
        assert isinstance(failed["message"], str)
        assert failed["state"] == "失败" and "已入库" in failed["message"]
    assert market.get_versions()["extended"] == "2026-09"
    media.rename(media.with_name("已拔出"))
    (recovered, _), _ = tick()
    assert isinstance(recovered["message"], str)
    assert recovered["state"] == "无变化" and "恢复最新发布版本" in recovered["message"]
    assert len(tick()[0]) == 2 and market.get_versions()["extended"] == "2026-10"
    with db_conn() as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM ev_snapshots WHERE month='2026-10' AND state='已入库'"
            ).fetchone()[0]
            == 1
        )


def test_retry_is_bounded_and_source_change_rearms(media, monkeypatch):
    schedule("offline")
    media.mkdir()
    path = deliver(media)

    def fail(path):
        raise OSError("传输被中断")

    with monkeypatch.context() as patch:
        patch.setattr(offline, "read_package", fail)
        for count in [1, 2, 2, 2]:
            runs, _ = tick()
            assert len(runs) == count and runs[0]["state"] == "失败"
    path.rename(media / ("replaced" + PACKAGE_SUFFIX))
    (added, _, _), _ = tick()
    assert added["state"] == "已入库"


def test_online_plan_and_disabled_plan_ignore_feed(media):
    schedule("online")
    media.mkdir()
    deliver(media)
    assert not tick()[0]
    with db_conn() as conn:
        tasks.update_scheduler_config(conn, False, 24, 1, "offline")
    assert not tick()[0] and market.get_versions()["extended"] == "2026-09"


@pytest.mark.parametrize("bad_path", ["relative", "//host/share", r"\\host\share"])
def test_invalid_paths_rejected_before_probing_network(media, monkeypatch, bad_path):
    monkeypatch.setenv(offline.FEED_DIR, bad_path)
    assert offline.inventory()["feed"]["state"] == "error"
    with pytest.raises(ValueError, match="绝对目录"):
        offline.inbox_signature()


def test_linked_package_ignored(media):
    media.mkdir()
    src = deliver(media)
    linked = media / ("linked" + PACKAGE_SUFFIX)
    try:
        linked.symlink_to(src)
    except OSError:
        pytest.skip("当前用户没有创建符号链接的权限")
    assert offline.inventory()["feed"]["file_count"] == 1
    with pytest.raises(ValueError, match="普通文件"):
        read_package(linked)


def test_mid_read_replacement_rejected(media, monkeypatch):
    media.mkdir()
    package = deliver(media)
    original = Path.open

    def replace(self, *args, **kwargs):
        if self == package:
            self.rename(media / "before.part")
            with original(self, "wb") as new_file:
                new_file.write(b"{}")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", replace)
    with pytest.raises(OSError, match="被更换"):
        read_package(package)


@pytest.mark.parametrize(("month", "status"), [("2026-10", 0), ("2026-11", 2)])
def test_collection_delivers_only_complete_package(tmp_path, monkeypatch, month, status):
    from scripts.capture import sales_month

    def collect(target, callback):
        assert target == month
        snap = load_json(BUNDLE / f"{target}.json")
        callback(snap)
        return snap

    monkeypatch.setattr(sales_month, "collect", collect)
    directory = tmp_path / "投递"
    directory.mkdir()
    output = tmp_path / "核验材料"
    assert (
        main([month, "--live", "--output", str(output), "--deliver-to", str(directory)]) == status
    )
    assert (output / "summary.json").is_file()
    files = list(directory.iterdir())
    if status == 2:
        assert not files
    else:
        assert len(files) == 1
        assert read_package(files[0]) == pack_snapshot(load_json(BUNDLE / f"{month}.json"))


def test_detached_device_does_not_block_valid_local_package(media, monkeypatch):
    schedule("offline")
    offline.stage_package(pack_snapshot(load_json(BUNDLE / "2026-10.json")))
    original = Path.samefile

    def unavailable(self, other):
        if self == media:
            raise OSError(errno.ENODEV, "介质未连接")
        return original(self, other)

    monkeypatch.setattr(Path, "samefile", unavailable)
    assert offline.inventory()["feed"]["state"] == "missing"
    (run,), _ = tick()
    assert run["state"] == "已入库"
    assert market.get_versions()["extended"] == "2026-10"
