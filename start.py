"""本机启动器。仅 start / install 可以安装依赖，其余命令均可离线使用。"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import importlib.util
import logging
import os
import site
import subprocess
import sys
import tempfile
import venv
from contextlib import ExitStack
from io import TextIOWrapper
from pathlib import Path

BASE = Path(__file__).resolve().parent
ENV = BASE / ".venv"
PY = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
MODULES = {
    "python-multipart": "multipart",
    "opentelemetry-api": "opentelemetry",
    "scikit-learn": "sklearn",
    "xgboost-cpu": "xgboost",
}


def _missing(requirements: str) -> list[str]:
    lines = [
        line.strip()
        for line in (BASE / requirements).read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not lines:
        return []
    importlib.invalidate_caches()
    try:
        from packaging.requirements import Requirement
    except ImportError:
        return ["packaging"]
    missing = []
    for line in lines:
        req = Requirement(line)
        if req.marker and not req.marker.evaluate():
            continue
        module = MODULES.get(req.name, req.name.replace("-", "_"))
        try:
            if (
                importlib.metadata.version(req.name) in req.specifier
                and importlib.util.find_spec(module) is not None
            ):
                if req.name in {"fastapi", "uvicorn", "pydantic"}:
                    importlib.import_module(module)
                continue
        except (importlib.metadata.PackageNotFoundError, ImportError):
            pass
        missing.append(line)
    return missing


def _usable_venv() -> bool:
    if not PY.is_file():
        return False
    if Path(sys.prefix).resolve() == ENV.resolve():
        return True
    return (
        subprocess.call(
            [str(PY), "-c", "import pip, sys; raise SystemExit(sys.version_info < (3, 10))"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        == 0
    )


def _environment(command: str) -> None:
    if not _usable_venv() and command in {"start", "install"}:
        if sys.version_info < (3, 10):
            raise SystemExit("需要 Python 3.10 及以上，推荐 3.11 或 3.12")
        print("正在创建 .venv …", flush=True)
        # 与 python -m venv 一致，保留依赖解释器相对路径查找动态库的 Python 安装。
        venv.create(ENV, with_pip=True, clear=ENV.exists(), symlinks=os.name != "nt")
    if PY.is_file() and Path(sys.prefix).resolve() != ENV.resolve():
        os.environ.pop("__PYVENV_LAUNCHER__", None)
        os.environ.pop("PYTHONHOME", None)
        args = [str(PY), str(BASE / "start.py"), *sys.argv[1:]]
        if os.name == "nt":
            raise SystemExit(subprocess.call(args))
        os.execv(str(PY), args)
    if sys.version_info < (3, 10):
        raise SystemExit("需要 Python 3.10 及以上，推荐 3.11 或 3.12")
    missing = _missing("requirements.txt")
    if command == "install" or (command == "start" and missing):
        pip = [sys.executable, "-m", "pip", "install", "-r"]
        subprocess.check_call([*pip, "requirements.txt"])
        site.main()
        if still := _missing("requirements.txt"):
            subprocess.check_call(
                [sys.executable, "-m", "pip", "install", "--force-reinstall", *still]
            )
            site.main()
        if subprocess.call([*pip, "requirements-optional.txt"]):
            print("可选的 XGBoost 未安装，其余算法可继续使用")
        site.main()
    elif missing:
        raise SystemExit("缺少依赖或版本不匹配，请执行 start.py install\n" + "\n".join(missing))
    elif _missing("requirements-optional.txt"):
        print("提示：缺少可选 XGBoost，可运行 start.py install")


def main() -> None:
    parser = argparse.ArgumentParser(description="新能源汽车需求预测系统本机管理")
    parser.add_argument(
        "command",
        nargs="?",
        default="start",
        choices=(
            "start",
            "install",
            "init-admin",
            "check",
            "health",
            "stop",
            "backup",
            "verify",
            "drill",
            "restore",
        ),
    )
    parser.add_argument("bundle", nargs="?", type=Path, help="备份包目录")
    parser.add_argument(
        "--profile",
        choices=("dev", "demo", "local", "showcase"),
        help="showcase 启动独立的临时答辩环境，公开账号见 README",
    )
    parser.add_argument("--port", type=int)
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--apply", action="store_true", help="确认将备份包恢复到所选环境")
    args = parser.parse_args()
    if (args.command in {"verify", "drill", "restore"}) != bool(args.bundle):
        parser.error("仅 verify、drill、restore 需要提供备份包目录")
    if args.command == "restore" and not args.apply:
        parser.error("请先执行 drill 演练，正式恢复需加 --apply")
    if args.profile:
        os.environ["NEV_PROFILE"] = args.profile
    if os.environ.get("NEV_PROFILE") == "showcase":
        if args.profile != "showcase" or args.command not in {"start", "health", "stop"}:
            parser.error("临时答辩环境须显式指定 --profile showcase，仅支持启动、health 和 stop")
        os.environ.pop("NEV_PORT", None)
    if args.port is not None:
        os.environ["NEV_PORT"] = str(args.port)
    os.chdir(BASE)
    _environment(args.command)
    if args.command == "install":
        return
    with ExitStack() as stack:
        db = None
        if args.profile == "showcase" and args.command == "start":
            # 配置在导入时读取。公开账号与附件只在本次进程的空目录中存在。
            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="nev-showcase-"))
            stack.callback(logging.shutdown)  # Windows 清理临时目录前须关闭日志文件。
            for key in (
                "NEV_UPLOAD_DIR",
                "NEV_UPDATES_DIR",
                "NEV_BACKUP_DIR",
                "NEV_LOG_DIR",
                "NEV_RESEARCH_DIR",
                "NEV_SALES_FEED_DIR",
                "SALES_FILE",
                "SPECS_FILE",
            ):
                os.environ.pop(key, None)
            db = Path(directory) / "system.db"
            os.environ["NEV_DB_FILE"] = str(db)
        from backend.cli import execute

        execute(args, showcase_db=db)


if __name__ == "__main__":
    # Windows 重定向到文件或管道时可能使用旧代码页，中文路径和错误信息不能丢失。
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper) and not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print(f"操作失败：{exc}", file=sys.stderr)
        raise SystemExit(1)
