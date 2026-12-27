"""用独立进程在 SQLite 提交边界退出，检查重启后的本机收件目录。"""

import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from backend.collection.sales_package import PACKAGE_SUFFIX, pack_snapshot
from backend.core import config
from backend.core.database import db_conn
from backend.services import offline_sales, update_worker
from backend.verification.audit import BUNDLE, load_json

URL = "/api/update-center/offline-packages"
CRASH = """
import os, sys
from backend.collection.sales_package import pack_snapshot
from backend.core.database import db_conn
from backend.core.security import resolve_session_user
from backend.services.update_service import stage_sales_package
from backend.verification.audit import BUNDLE, load_json

actor = resolve_session_user(sys.stdin.read())
with db_conn() as probe:
    cls = type(probe)
commit = cls.commit
def crash(conn):
    if sys.argv[1] == "after":
        commit(conn)
    os._exit(42)
cls.commit = crash
stage_sales_package(pack_snapshot(load_json(BUNDLE / "2026-10.json")), actor)
"""


def _package():
    return pack_snapshot(load_json(BUNDLE / "2026-10.json"))


def _upload(client, headers):
    return client.post(URL, headers=headers, files={"file": ("month.json", _package())})


@pytest.mark.parametrize("phase", ["before", "after"])
def test_process_exit_at_audit_commit(client, register_login, phase):
    _, admin = register_login(admin=True)
    directory = offline_sales.inbox()
    # 旧凭据属于另一次被取走的同名包，不得使本次未提交文件自动转正。
    prior = _upload(client, admin)
    assert prior.status_code == 200
    target = directory / prior.json()["name"]
    target.unlink()
    before = offline_sales.inbox_signature()
    child = subprocess.run(
        [sys.executable, "-B", "-c", CRASH, phase],
        cwd=config.ROOT,
        env={
            **os.environ,
            "NEV_DB_FILE": str(config.get_db_file()),
            "NEV_UPDATES_DIR": str(config.UPDATES_DIR),
        },
        input=admin["Authorization"].split()[1],
        text=True,
        timeout=90,
    )
    assert child.returncode == 42
    assert not target.exists() and offline_sales.inbox_signature() == before
    (pending,) = directory.glob("*.part")
    with db_conn() as conn:
        audits = conn.execute(
            "SELECT detail FROM audit_logs WHERE action='update_center.stage_package'"
        ).fetchall()
        assert len(audits) == len({row[0] for row in audits}) == (2 if phase == "after" else 1)

    update_worker.init_update_db()
    if phase == "before":
        assert not target.exists() and offline_sales.inbox_signature() == before
        assert pending.read_bytes() == _package()
        assert _upload(client, admin).json()["created"]
    else:
        assert target.read_bytes() == _package()
        assert list(directory.glob("*.part")) == []
    assert not _upload(client, admin).json()["created"]
    assert target.read_bytes() == _package()


def test_rename_failure_preserves_receipt_and_checks_recovery(client, register_login, monkeypatch):
    _, admin = register_login(admin=True)
    local = offline_sales.inbox()

    def fail_rename(self, target):
        raise PermissionError("模拟收件目录只读")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_rename)
        failed = _upload(client, admin)
    assert failed.status_code == 503 and "已暂存" in failed.json()["detail"]
    assert not offline_sales.inbox_signature()
    (pending,) = local.glob("*.part")
    raw = pending.read_bytes()
    assert raw == _package()
    with db_conn() as conn:
        audit = conn.execute(
            "SELECT result,detail FROM audit_logs WHERE action='update_center.stage_package'"
        ).fetchone()
        assert audit["result"] == "staged" and pending.name in audit["detail"]
    # 传输包字节变化但依旧可以解析时也不能使用原凭据。
    pending.write_bytes(raw + b" ")
    offline_sales.recover_web_uploads()
    assert not offline_sales.inbox_signature() and pending.read_bytes() == raw + b" "
    pending.write_bytes(raw)
    # 手工投递的同名文件不可以被恢复程序覆盖。
    target = local / f"2026-10-{sha256(raw).hexdigest()}{PACKAGE_SUFFIX}"
    target.write_bytes(b"preserve")
    offline_sales.recover_web_uploads()
    assert target.read_bytes() == b"preserve" and pending.read_bytes() == raw
    target.unlink()
    offline_sales.recover_web_uploads()
    assert target.read_bytes() == raw and not pending.exists()


def test_recovery_error_does_not_block_startup_or_probe_external_directory(
    tmp_path, monkeypatch, caplog
):
    local = offline_sales.inbox()
    external = tmp_path / "media"
    external.mkdir()
    monkeypatch.setenv(offline_sales.FEED_DIR, str(external))
    checked = []

    def unavailable(directory, approved):
        checked.append(directory)
        raise PermissionError("暂时不可读")

    monkeypatch.setattr(offline_sales, "recover_uploads", unavailable)
    update_worker.init_update_db()
    assert checked == [local] and "暂存月包恢复未完成" in caplog.text
