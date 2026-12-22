"""加载应用时也使用独立库，避免检查误触本机采集任务。"""

import os
import tempfile
from pathlib import Path

_init = tempfile.TemporaryDirectory()
os.environ["NEV_DB_FILE"] = str(Path(_init.name) / "initial.db")
