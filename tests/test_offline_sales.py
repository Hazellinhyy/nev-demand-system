"""只在测试库中模拟缺月、发布被拒和重启，不采集外网、不写原始证据。"""

import json

import pytest

from backend.collection.sales_package import (
    MAX_PACKAGE_BYTES,
    PACKAGE_SUFFIX,
    pack_snapshot,
    unpack_snapshot,
)
from backend.core import config
from backend.core.database import db_conn
from backend.repositories import snapshot_repository as snapshots
from backend.services import market_service as market
from backend.services import offline_sales as offline
from backend.services import update_worker as worker
from backend.verification.audit import BUNDLE, load_json
from scripts.capture.sales_month import main

pytestmark = pytest.mark.usefixtures("isolated_local_db")


def original(month):
    return load_json(BUNDLE / (month + ".json"))


def package(month="2026-10"):
    return pack_snapshot(original(month))


@pytest.fixture
def job(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "UPDATES_DIR", tmp_path / "updates")
    monkeypatch.setattr(worker, "collect", lambda *_: pytest.fail("离线模式不能发起网页采集"))
    with db_conn() as conn:
        return conn.execute("INSERT INTO ev_runs(state) VALUES('运行中')").lastrowid


def test_cli_and_upload_are_non_destructive(tmp_path, job):
    source = BUNDLE / "2026-10.json"
    path = tmp_path / ("2026-10" + PACKAGE_SUFFIX)
    command = ["2026-10", "--pack", str(source), "--output", str(path)]
    assert main(command) == 0
    assert main(["2026-10", "--replay", str(path)]) == 0
    assert main(["2026-09", "--replay", str(path)]) == 1
    assert main(["2026-11", "--replay", str(BUNDLE / "2026-11.json")]) == 2
    with pytest.raises(SystemExit) as raised:
        main(command)
    assert raised.value.code == 1
    data = path.read_bytes()
    assert unpack_snapshot(data) == original("2026-10")
    assert offline.publish_pending(job, "测试")[0] == "无变化"
    first = offline.stage_package(data)
    assert first["created"] and first["row_count"] == 629
    assert first["sha256"] == original("2026-10")["sha256"]
    assert offline.stage_package(data) == {**first, "created": False}
    assert offline.inventory() == {
        "file_count": 1,
        "files": [first["name"]],
        "directory": str(offline.inbox()),
    }
    destination = offline.inbox() / first["name"]
    destination.write_bytes(b"broken")
    with pytest.raises(ValueError, match="同名"):
        offline.stage_package(data)
    assert destination.read_bytes() == b"broken"
    assert offline.publish_pending(job, "测试")[0] == "异常隔离"


def test_invalid_package_never_staged(job):
    damaged = json.loads(package())
    damaged["snapshot"]["finished"] = None
    for data in [
        b'{"a":1,"a":2}',
        b"not json",
        bytes(MAX_PACKAGE_BYTES + 1),
        json.dumps(damaged).encode(),
        json.dumps(original("2026-10")).encode(),
    ]:
        with pytest.raises(ValueError):
            offline.stage_package(data)
    for change in [
        {"source": "https://invalid.example/"},
        {"complete": False},
        {"page_count": 1},
        {"started": "2026-10-01T08:00:00+08:00"},
        {"requests": [{"status": 403}]},
    ]:
        with pytest.raises(ValueError):
            pack_snapshot({**original("2026-10"), **change})
    for month in ("2026-05", "2026-11"):
        with pytest.raises(ValueError):
            package(month)
    assert not offline.inventory()["file_count"]


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ('"month":"2026-11"', "重复字段"),
        ('"extra":{"page":2,"page":1}', "重复字段"),
        ('"extra":NaN', "非有限"),
        ('"extra":1e999', "非有限"),
        ('"extra":' + "[" * 64 + "]" * 64, "嵌套过深"),
    ],
    ids=["month-conflict", "nested-conflict", "nan", "overflow", "deep"],
)
def test_ambiguous_source_cannot_be_replayed_packed_or_delivered(
    tmp_path, capsys, no_external_network, field, message
):
    raw = (BUNDLE / "2026-10.json").read_text(encoding="utf-8")
    source = tmp_path / "snapshot.json"
    source.write_text(raw.replace("{", "{" + field + ",", 1), encoding="utf-8")
    delivery = tmp_path / "delivery"
    delivery.mkdir()
    package_path = tmp_path / ("2026-10" + PACKAGE_SUFFIX)
    for args in (
        ["--replay", str(source)],
        ["--pack", str(source), "--output", str(package_path), "--deliver-to", str(delivery)],
    ):
        with pytest.raises(SystemExit) as error:
            main(["2026-10", *args])
        assert error.value.code == 1
        assert message in capsys.readouterr().err
    assert not package_path.exists() and not list(delivery.iterdir())


def test_november_empty_result_retains_no_sales(no_external_network, capsys):
    source = config.ROOT / "docs" / "验收样例" / "2026-11空榜二次复查.json"
    assert main(["2026-11", "--replay", str(source)]) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "unpublished" and result["evidence"] == "empty_notice"
    assert result["sales"] is result["sha256"] is None


def test_conflicting_packages_refused_even_with_valid_hashes(job):
    from backend.collection.oweidata import CAPTURE_FORMAT, COLUMNS, digest

    offline.stage_package(package())
    snap = original("2026-10")
    # 只调整真实报价区间的分隔符，模拟同月来源修订，不改销量和价格数值。
    snap["rows"][0][5] = snap["rows"][0][5].replace(" - ", "-")
    snap.update(capture_format=CAPTURE_FORMAT, columns=COLUMNS, sha256=digest(snap["rows"]))
    for page in snap["pages"]:
        rows = snap["rows"][page["start"] - 1 : page["end"]]
        cells = [[str(r[1]), r[2], str(r[3]), r[4], r[5], "2026年10月"] for r in rows]
        page.update(cells=cells, cells_sha256=digest(cells), sha256=digest(rows))
    offline.stage_package(pack_snapshot(snap))
    state, msg = offline.publish_pending(job, "测试")
    assert state == "异常隔离" and "多份冲突" in msg
    with db_conn() as conn:
        assert snapshots.snapshots_for_task(conn, job) == []


def test_gap_conflict_cutoff_and_shared_gate_rollback(job):
    inbox = offline.inbox()
    with db_conn() as conn:
        # 保留十月对照，模拟尚未发布任何补充月份的测试库。
        conn.execute("UPDATE ev_snapshots SET state='对照样本' WHERE state='已入库'")
    (inbox / ("first" + PACKAGE_SUFFIX)).write_bytes(package("2026-07"))
    state, message = offline.publish_pending(job, "测试")
    assert state == "异常隔离" and "缺少 2026-06" in message
    (inbox / ("last" + PACKAGE_SUFFIX)).write_bytes(package("2026-06"))
    state, message = offline.publish_pending(job, "测试", cutoff="2026-07")
    assert state == "异常隔离" and "超出" in message
    # 8 月实采原件存在跨页重复，已有随包原件适用专门修订，离线新增不能借用豁免。
    bad = inbox / ("2026-08" + PACKAGE_SUFFIX)
    bad.write_bytes(package("2026-08"))
    state, message = offline.publish_pending(job, "测试")
    assert state == "异常隔离" and "跨页重复" in message
    with db_conn() as conn:
        assert worker.next_month(conn) == "2026-06"
        assert snapshots.snapshots_for_task(conn, job) == []
    bad.unlink()
    state, message = offline.publish_pending(job, "测试")
    assert state == "已入库" and "1208" in message
    assert market.get_versions()["extended"] == "2026-07"
    assert market.get_versions()["baseline"] == "2026-05"
    with db_conn() as conn:
        ordered = sorted(snapshots.snapshots_for_task(conn, job), key=lambda r: r["id"])
        assert [r["month"] for r in ordered] == ["2026-06", "2026-07"]
        # 模拟已有快照记录与外来包冲突。只能拒绝，不能覆盖。
        conn.execute(
            "UPDATE ev_snapshots SET body=? WHERE task_id=? AND month='2026-06'",
            (json.dumps({"sha256": "different"}), job),
        )
    state, message = offline.publish_pending(job, "测试")
    assert state == "异常隔离" and "冲突" in message


def test_replay_recovers_after_publication_interrupt_and_restart(job, monkeypatch):
    with db_conn() as conn:
        conn.execute("UPDATE ev_snapshots SET state='对照样本' WHERE month='2026-10'")
        pending = worker.add_snapshot(conn, original("2026-10"), "待校验样本")
    worker.reload_view()
    assert market.get_versions()["extended"] == "2026-09"
    offline.stage_package(package())
    (offline.inbox() / ("duplicate" + PACKAGE_SUFFIX)).write_bytes(package())
    (offline.inbox() / "incomplete.part").write_bytes(b"unfinished")

    def interrupted():
        raise RuntimeError("刷新中断")

    with monkeypatch.context() as patch:
        patch.setattr(offline.publication, "reload_view", interrupted)
        state, message = offline.publish_pending(job, "测试")
        assert state == "失败" and "已入库" in message
    assert market.get_versions()["extended"] == "2026-09"
    state, message = offline.publish_pending(job, "测试")
    assert state == "无变化" and "已恢复" in message
    assert market.get_versions()["extended"] == "2026-10"
    assert len(market.get_extended_sales()) == 71717
    with db_conn() as conn:
        assert len(snapshots.snapshots_for_task(conn, job)) == 1
        record = snapshots.snapshot_record(conn, pending)
        assert record is not None and record["state"] == "待校验"
    version = market.EXTENDED.version_digest
    worker.init_update_db()
    assert offline.publish_pending(job, "测试")[0] == "无变化"
    assert market.EXTENDED.version_digest == version
    with db_conn() as conn:
        assert len(snapshots.snapshots_for_task(conn, job)) == 1
        assert worker.next_month(conn) == "2026-11"
