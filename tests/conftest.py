"""在导入应用前隔离运行目录。收集测试不会建库或启动调度器。"""

import os
import shutil
import socket
import tempfile
from pathlib import Path

import pytest

# 测试不可接入实际移动设备或本机同步目录。
os.environ.pop("NEV_SALES_FEED_DIR", None)
_init = tempfile.TemporaryDirectory()
_root = Path(_init.name)
for key, name in {
    "DB_FILE": "seed.db",
    "UPLOAD_DIR": "uploads",
    "UPDATES_DIR": "updates",
    "BACKUP_DIR": "backups",
    "LOG_DIR": "logs",
}.items():
    os.environ["NEV_" + key] = str(_root / name)


@pytest.fixture
def no_external_network(monkeypatch):
    # Windows 的 asyncio 使用回环地址构造 socketpair。仅放行本机回环连接。
    def guard(connect):
        def checked(sock, address):
            if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1"):
                return connect(sock, address)
            pytest.fail("离线操作不应访问外部网络")

        return checked

    for method in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, method, guard(getattr(socket.socket, method)))


@pytest.fixture(scope="session")
def seed_db():
    from backend.core import config
    from backend.services.update_worker import init_update_db

    assert config.get_db_file() == _root / "seed.db"
    init_update_db()
    return config.get_db_file()


@pytest.fixture
def isolated_local_db(seed_db, tmp_path, monkeypatch):
    from backend.core import config
    from backend.services import market_service

    db = tmp_path / "test.db"
    shutil.copyfile(seed_db, db)
    monkeypatch.setattr(market_service, "EXTENDED", market_service.EXTENDED)
    monkeypatch.setattr(config, "DB_FILE", db)
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "UPDATES_DIR", tmp_path / "updates")
    config.UPLOAD_DIR.mkdir()
    yield db
    db.unlink(missing_ok=True)
