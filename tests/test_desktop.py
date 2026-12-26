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
