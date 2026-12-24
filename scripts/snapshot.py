"""在命令行进程的临时库中加载随包快照，不读写本机运行库。"""

from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.core import config
from backend.core.version_context import ACTIVE


@contextmanager
def isolated_snapshot(version: str = "baseline"):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        paths = {
            "DB_FILE": root / "snapshot.db",
            "UPLOAD_DIR": root / "uploads",
            "UPDATES_DIR": root / "updates",
            "BACKUP_DIR": root / "backups",
            "LOG_DIR": root / "logs",
        }
        previous = {key: getattr(config, key) for key in paths}
        token = ACTIVE.set(version)
        try:
            for key, value in paths.items():
                setattr(config, key, value)
            if config.get_db_file() != paths["DB_FILE"]:
                raise RuntimeError("无法切换到临时数据库，已取消复核")
            from backend.services.update_worker import init_update_db

            init_update_db()
            yield
        finally:
            ACTIVE.reset(token)
            for key, value in previous.items():
                setattr(config, key, value)
