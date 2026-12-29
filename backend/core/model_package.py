"""项目千问模型的本机安装、完整性校验和 Ollama 进程生命周期。仅安装命令下载。"""

# cspell:words qwen toolcall gguf modelfile ollama LOCALAPPDATA
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import time
import urllib.request
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / "models"
FILENAME = "student-qwen2.5-1.5b-toolcall-v5-r16-q4_k_m.gguf"
TAG = "model-qwen2.5-1.5b-v1"
MODEL = "nev-qwen2.5:1.5b-toolcall-v5-r16"
SIZE = 986_048_128
SHA256 = "da9500953d04f9857ed37012de216f7119d66ee0bb418b51869915d4548a7604"
URL = f"https://github.com/Hazellinhyy/nev-demand-system/releases/download/{TAG}/{FILENAME}"
HOST = "127.0.0.1"
PORT = 11434


def matches(metadata: dict) -> bool:
    """Ollama 将 GGUF 的内容摘要写到导出 Modelfile 的 FROM 行。"""
    if metadata.get("remote_host") or metadata.get("remote_model"):
        return False
    return any(
        line.startswith("FROM ")
        and re.split(r"[/\\]", line[5:].strip().strip('"'))[-1]
        in {f"sha256-{SHA256}", f"sha256:{SHA256}"}
        for line in str(metadata.get("modelfile", "")).splitlines()
    )


def verify(path: Path) -> None:
    if path.is_symlink() or not path.is_file() or path.stat().st_size != SIZE:
        raise ValueError(f"模型不是完整的 {SIZE:,} 字节 GGUF 文件，请检查 {path}")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != SHA256:
        raise ValueError(f"模型 SHA-256 不匹配，停止导入。请检查 {path}")


def obtain() -> Path:
    """断点文件与正式文件分开。下载中断后保留已接收字节，错误文件不能入库。"""
    path = DIRECTORY / FILENAME
    if path.exists():
        verify(path)
        return path
    partial = path.with_suffix(".gguf.part")
    if partial.is_symlink():
        raise ValueError("模型下载临时文件不能是符号链接")
    size = partial.stat().st_size if partial.exists() else 0
    if size >= SIZE:
        if size == SIZE:
            try:
                verify(partial)
            except ValueError:
                pass
            else:
                partial.replace(path)
                return path
        size = 0
    print(f"从项目 Release 取得 {FILENAME}，共 {SIZE:,} 字节。可中断后继续。", flush=True)
    headers = {"Accept-Encoding": "identity"}
    if size:
        headers["Range"] = f"bytes={size}-"
    req = urllib.request.Request(URL, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as response:
        if not response.geturl().startswith("https://"):
            raise ValueError("模型下载只允许 HTTPS")
        if response.status == 200:
            size = 0
        elif response.status != 206 or response.headers.get("Content-Range") != (
            f"bytes {size}-{SIZE - 1}/{SIZE}"
        ):
            raise ValueError("模型续传区间不符")
        progress = size // (64 * 1024**2)
        with partial.open("ab" if size else "wb") as out:
            for block in iter(lambda: response.read(1024 * 1024), b""):
                size += len(block)
                if size > SIZE:
                    raise ValueError("下载大小超过模型清单")
                out.write(block)
                if size // (64 * 1024**2) > progress:
                    print(f"模型下载 {100 * size / SIZE:.0f}%", flush=True)
                    progress += 1
    verify(partial)
    partial.replace(path)
    return path


def _executable() -> str | None:
    binary = shutil.which("ollama")
    if binary:
        return binary
    for path in (
        Path("/opt/homebrew/bin/ollama"),
        Path("/usr/local/bin/ollama"),
        Path("/Applications/Ollama.app/Contents/Resources/ollama"),
        Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Programs/Ollama/ollama.exe",
    ):
        if path.is_file():
            return str(path)
    return None


def _metadata() -> dict | None:
    conn = HTTPConnection(HOST, PORT, timeout=4)
    try:
        conn.request(
            "POST", "/api/show", json.dumps({"model": MODEL}), {"Content-Type": "application/json"}
        )
        response = conn.getresponse()
        data = json.loads(response.read(1024 * 1024))
        if response.status == 404 and isinstance(data, dict) and "error" in data:
            return None
        if response.status != 200 or not isinstance(data, dict):
            raise ValueError("无法读取本机 Ollama 模型信息")
        return data
    finally:
        conn.close()


def _environment() -> dict[str, str]:
    return dict(
        os.environ, OLLAMA_HOST=f"{HOST}:{PORT}", OLLAMA_NO_CLOUD="1", NO_PROXY=HOST, no_proxy=HOST
    )


def _import(binary: str, allow_download: bool) -> None:
    existing = _metadata()
    if existing is not None:
        if not matches(existing):
            raise ValueError(f"已存在同名但来源不同的 {MODEL}，未覆盖")
        if allow_download:
            print("Ollama 中已安装相同权重，跳过下载和重复导入。")
        return
    if not allow_download and not (DIRECTORY / FILENAME).is_file():
        return
    path = obtain()
    print(f"已核实 {path.name}，正在导入项目专用模型。", flush=True)
    recipe = DIRECTORY / "Modelfile"
    if recipe.read_text(encoding="utf-8").strip() != f"FROM ./{FILENAME}":
        raise ValueError("模型导入配置与校验清单不符")
    subprocess.run(
        [binary, "create", MODEL, "-f", str(recipe)],
        env=_environment(),
        cwd=DIRECTORY,
        check=True,
        timeout=300,
    )
    if not matches(_metadata() or {}):
        raise ValueError("导入后未找到预期的模型权重")


@contextmanager
def runtime(*, install: bool = False):
    """复用已有的本机服务。只关闭本进程启动的服务，普通启动失败时保留数据直查。"""
    child = None
    try:
        try:
            binary = _executable()
            if binary:
                try:
                    _metadata()
                except ConnectionRefusedError:
                    child = subprocess.Popen(
                        [binary, "serve"],
                        env=_environment(),
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    # 首次启动可能先监听端口再探测硬件，此时首个查询可能超时。
                    deadline = time.monotonic() + 45
                    while time.monotonic() < deadline:
                        time.sleep(0.2)
                        try:
                            _metadata()
                            break
                        except (ConnectionRefusedError, TimeoutError, ConnectionResetError):
                            if child.poll() is not None:
                                raise RuntimeError("本机 Ollama 服务无法启动") from None
                    else:
                        raise RuntimeError("本机 Ollama 启动超时")
                _import(binary, install)
            elif install:
                raise RuntimeError(
                    "请先安装 Ollama（https://ollama.com/download），再运行 install-model"
                )
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.SubprocessError,
            HTTPException,
        ) as exc:
            if install:
                raise
            logging.warning("项目模型暂未就绪（%s），仍可使用本机数据直查", type(exc).__name__)
        yield
    finally:
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
