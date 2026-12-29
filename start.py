"""本机启动器。start / install 管理 Python 依赖，install-model 单独安装并实测本机模型。"""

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


def _default_showcase(command: str) -> bool:
    """无配置的桌面入口开独立体验库，显式部署和运维沿用原来的数据库。"""
    return command in {"start", "health", "stop"} and not any(
        key.startswith("NEV_") or key in {"SALES_FILE", "SPECS_FILE"} for key in os.environ
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="新能源汽车需求预测系统本机管理")
    parser.add_argument(
        "command",
        nargs="?",
        default="start",
        choices=(
            "start",
            "install",
            "install-model",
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
        help="直接启动即可体验。需要长期保存请显式选择 local 或 demo",
    )
    parser.add_argument("--port", type=int)
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--apply", action="store_true", help="确认将备份包恢复到所选环境")
    args = parser.parse_args()
    if (args.command in {"verify", "drill", "restore"}) != bool(args.bundle):
        parser.error("仅 verify、drill、restore 需要提供备份包目录")
    if args.command == "restore" and not args.apply:
        parser.error("请先执行 drill 演练，正式恢复需加 --apply")
    implicit_showcase = not args.profile and _default_showcase(args.command)
    args.desktop = implicit_showcase and args.command == "start"
    if implicit_showcase:
        args.profile = "showcase"
    if (args.profile or os.getenv("NEV_PROFILE")) == "showcase" and (
        args.profile != "showcase" or args.command not in {"start", "health", "stop"}
    ):
        parser.error("临时演示仅支持启动、health 和 stop。请直接启动或显式指定 --profile showcase")
    # 切换到项目解释器时可能会重新执行当前脚本，不能把本次推断的配置当作部署者的环境变量。
    os.chdir(BASE)
    if args.command == "install-model":
        if sys.version_info < (3, 10):
            raise SystemExit("安装模型需要 Python 3.10 或更高版本")
        from backend.core import model_package
        from backend.services import local_model

        with model_package.runtime(install=True):
            model, _, _ = local_model.compose(
                "月榜有什么用？",
                ["月榜记录样本销量。"],
                ["未交付订单需另行核对。"],
                ["查看月度走势？"],
            )
            if model != model_package.MODEL:
                raise RuntimeError("已检查本地权重，但项目模型未完成实际推理。请检查本机 Ollama。")
            print(f"模型已就绪，本机推理通过。{model}")
        return
    _environment(args.command)
    if args.command == "install":
        return
    if args.profile:
        os.environ["NEV_PROFILE"] = args.profile
    if args.profile == "showcase":
        os.environ.pop("NEV_PORT", None)
    if args.port is not None:
        os.environ["NEV_PORT"] = str(args.port)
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
