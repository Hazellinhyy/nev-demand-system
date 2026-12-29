"""跨系统检出、启动器包名和重定向中文的回归测试。"""

import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

import start
from backend.db.migrator import verify_research_files

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not shutil.which("git"), reason="跨平台检出测试需要 Git")
def test_windows_checkout_preserves_source_material(tmp_path):
    # 在独立仓库复现 core.autocrlf=true，不能改当前检出、全局 Git 配置或原件。
    for key in (".gitattributes", "run_mac_linux.sh", "run_mac.command", "run_windows.bat"):
        shutil.copyfile(ROOT / key, tmp_path / key)
    for name in ("data/research", "backend/db/migrations"):
        shutil.copytree(ROOT / name, tmp_path / name)
    folder = tmp_path / "evidence"
    folder.mkdir()
    shutil.copyfile(ROOT / "evidence/benchmark.json", folder / "benchmark.json")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    for args in (["init", "-q"], ["add", "."], ["checkout-index", "-a", "--prefix=test/"]):
        subprocess.run(
            ["git", "-c", "core.autocrlf=true", *args], cwd=tmp_path, env=env, check=True
        )
    checked = tmp_path / "test"
    verify_research_files(checked / "data/research")
    for name in (
        "run_mac.command",
        "run_mac_linux.sh",
        "backend/db/migrations/0001_initial_schema.sql",
        "evidence/benchmark.json",
    ):
        assert (checked / name).read_bytes() == (ROOT / name).read_bytes()
        assert b"\r\n" not in (checked / name).read_bytes()
    assert b"\r\n" in (checked / "run_windows.bat").read_bytes()


def test_cpu_xgboost_distribution_uses_xgboost_import(tmp_path, monkeypatch):
    (tmp_path / "optional.txt").write_text("xgboost-cpu>=2,<4\n", encoding="utf-8")
    monkeypatch.setattr(start, "BASE", tmp_path)
    monkeypatch.setattr(
        start.importlib.metadata, "version", lambda name: "3.0" if name == "xgboost-cpu" else "0"
    )
    monkeypatch.setattr(
        start.importlib.util, "find_spec", lambda name: object() if name == "xgboost" else None
    )
    assert start._missing("optional.txt") == []


def test_redirected_check_handles_legacy_console_encoding(tmp_path):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("NEV_") and k not in {"SALES_FILE", "SPECS_FILE"}
    }
    db = tmp_path / "毕设 演示 #1" / "系统.db"
    env.update(PYTHONIOENCODING="ascii", NEV_DB_FILE=str(db), PIP_NO_INDEX="1")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    check = subprocess.run(
        [sys.executable, str(ROOT / "start.py"), "check", "--profile", "demo", "--port", str(port)],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    )
    assert check.returncode == 0, check.stderr
    assert str(db) in check.stdout and "摘要校验通过" in check.stdout
    assert not db.exists()


def test_transaction_releases_file_on_success_and_rollback(tmp_path):
    import sqlite3

    from backend.core.database import db_conn

    path = tmp_path / "释放.db"
    with db_conn(path) as successful:
        successful.execute("create table sample (value integer)")
        successful.execute("insert into sample values (1)")
    with pytest.raises(sqlite3.ProgrammingError):
        successful.execute("select 1")
    failed = None
    with pytest.raises(RuntimeError, match="中断"):
        with db_conn(path) as failed:
            failed.execute("insert into sample values (2)")
            raise RuntimeError("中断")
    assert failed is not None
    with pytest.raises(sqlite3.ProgrammingError):
        failed.execute("select 1")
    with db_conn(path) as check:
        assert [r[0] for r in check.execute("select value from sample")] == [1]
    # 所有连接变量仍存活时也必须释放文件，Windows 不允许删除打开的库。
    path.unlink()


def test_offline_guard_allows_asyncio_and_rejects_external_addresses(no_external_network):
    import asyncio

    asyncio.run(asyncio.sleep(0))
    with socket.socket() as sock:
        for operation in (sock.connect, sock.connect_ex):
            with pytest.raises(pytest.fail.Exception, match="外部网络"):
                operation(("example.invalid", 443))


def test_desktop_defaults_are_isolated_and_keep_explicit_deployments(monkeypatch):
    for key in list(os.environ):
        if key.startswith("NEV_") or key in {"SALES_FILE", "SPECS_FILE"}:
            monkeypatch.delenv(key)
    for command in ("start", "health", "stop"):
        assert start._default_showcase(command)
    for command in ("check", "backup", "restore", "init-admin"):
        assert not start._default_showcase(command)
    for key in ("NEV_PROFILE", "NEV_DB_FILE", "NEV_PORT", "SALES_FILE", "SPECS_FILE"):
        with monkeypatch.context() as custom:
            custom.setenv(key, "custom")
            assert not start._default_showcase("start")


def test_double_click_checks_the_actual_showcase_lock(tmp_path, monkeypatch, no_external_network):
    from io import BytesIO
    from unittest.mock import Mock

    from backend import cli

    control = tmp_path / "instance-8003"
    monkeypatch.setattr(cli.cfg, "PORT", 8003)
    opened = []
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)
    opener = Mock()
    monkeypatch.setattr(cli.urllib.request, "build_opener", lambda *_: opener)
    url = "http://127.0.0.1:8003/"

    class Reply(BytesIO):
        def geturl(self):
            return url + "api/versions"

    with cli.instance_lock(control):
        assert not control.exists()
        opener.open.return_value = Reply(b'{"showcase":false}')
        assert not cli._open_running_showcase(control)
        opener.open.return_value = Reply(b'{"showcase":true}')
        assert cli._open_running_showcase(control)
    assert not cli._open_running_showcase(control)
    assert opened == [url]
