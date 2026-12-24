"""本机启动器。仅 start / install 可以安装依赖，其余命令均可离线使用。"""

from __future__ import annotations

import argparse
import importlib.metadata
import os
import subprocess
import sys
import venv
from pathlib import Path

BASE = Path(__file__).resolve().parent
ENV = BASE / ".venv"
PY = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _missing(requirements: str) -> list[str]:
    try:
        from packaging.requirements import Requirement
    except ImportError:
        return ["packaging"]
    missing = []
    for line in (BASE / requirements).read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        req = Requirement(line)
        if req.marker and not req.marker.evaluate():
            continue
        try:
            if importlib.metadata.version(req.name) in req.specifier:
                continue
        except importlib.metadata.PackageNotFoundError:
            pass
        missing.append(line)
    return missing


def _environment(command: str) -> None:
    if not PY.exists() and command in {"start", "install"}:
        print("正在创建 .venv …", flush=True)
        # 与 python -m venv 一致，保留依赖解释器相对路径查找动态库的 Python 安装。
        venv.create(ENV, with_pip=True, symlinks=os.name != "nt")
    if PY.is_file() and Path(sys.prefix).resolve() != ENV.resolve():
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
        if subprocess.call([*pip, "requirements-optional.txt"]):
            print("可选的 XGBoost 未安装，其余算法可继续使用")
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
    parser.add_argument("--profile", choices=("dev", "demo", "local"))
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
    if args.port is not None:
        os.environ["NEV_PORT"] = str(args.port)
    os.chdir(BASE)
    _environment(args.command)
    if args.command != "install":
        from backend.cli import execute

        execute(args)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print(f"操作失败：{exc}", file=sys.stderr)
        raise SystemExit(1)
