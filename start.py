"""本地启动器。第一次联网安装 Python 包，之后依赖文件不变即可离线启动。"""

import hashlib
import os
import subprocess
import sys
import threading
import time
import urllib.request
import venv
import webbrowser
from pathlib import Path

BASE = Path(__file__).resolve().parent
os.chdir(BASE)
WIN = sys.platform == "win32"
PY = BASE / ".venv" / ("Scripts/python.exe" if WIN else "bin/python")
URL = "http://127.0.0.1:8000"


def open_when_ready():
    get = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(150):
        time.sleep(1)
        try:
            with get.open(URL + "/api/health", timeout=2) as result:
                if result.status == 200:
                    webbrowser.open(URL)
                    return
        except OSError:
            pass


def start():
    if sys.version_info < (3, 10):
        raise SystemExit("Python 3.11 / 3.12 recommended. Minimum 3.10.")
    if not PY.exists():
        print("Creating .venv...", flush=True)
        venv.create(BASE / ".venv", with_pip=True)
    marker = BASE / ".venv" / "requirements.sha256"
    fingerprint = hashlib.sha256(
        Path("requirements.txt").read_bytes()
        + Path("requirements-optional.txt").read_bytes()
    ).hexdigest()
    if not marker.exists() or marker.read_text() != fingerprint:
        install = [str(PY), "-m", "pip", "install", "-r"]
        subprocess.check_call([*install, "requirements.txt"])
        if subprocess.call([*install, "requirements-optional.txt"]) != 0:
            print("Optional XGBoost unavailable. Other models are ready.", flush=True)
        marker.write_text(fingerprint)
    print("Starting... " + URL + "   Ctrl+C to stop", flush=True)
    threading.Thread(target=open_when_ready, daemon=True).start()
    subprocess.run(
        [
            str(PY),
            "-m",
            "uvicorn",
            "backend.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8000",
        ],
        check=True,
    )


if __name__ == "__main__":
    try:
        start()
    except KeyboardInterrupt:
        pass
