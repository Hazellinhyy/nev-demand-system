"""本机单进程运维入口。检查和恢复无需加载 ASGI 应用或启动任务调度器。"""

from __future__ import annotations

import getpass
import json
import logging
import os
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.request
import warnings
import webbrowser
from contextlib import closing, contextmanager, nullcontext
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .core import config as cfg
from .core.files import file_sha256
from .core.web_build import require_web_build
from .db import migrator

HOST = "127.0.0.1"
LOG = logging.getLogger("nev")


@contextmanager
def instance_lock(db: Path):
    """锁随文件描述符释放。保留锁文件，避免其他进程打开新 inode 绕过互斥。"""
    db.parent.mkdir(parents=True, exist_ok=True)
    with Path(str(db) + ".lock").open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt

                if not stream.tell():
                    stream.write(b"\0")
                    stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise BlockingIOError(f"当前数据库已被启动器或运维任务占用：{db}") from exc
        yield


def _locked(db: Path) -> bool:
    try:
        with instance_lock(db):
            return False
    except BlockingIOError:
        return True


def _stop(db: Path) -> None:
    if not db.parent.exists() or not _locked(db):
        print("该环境的启动器未运行")
        return
    # 仅向本项目的本地启动器发出退出请求，不通过 PID 发送系统信号。
    request = Path(str(db) + ".stop")
    request.touch()
    for _ in range(120):
        time.sleep(0.25)
        if not _locked(db):
            print("已停止")
            return
    raise TimeoutError("未在 30 秒内退出。请查看终端和日志，停止完成前勿恢复数据")


def _health() -> dict:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    url = f"http://{HOST}:{cfg.PORT}/api/health"
    with opener.open(url, timeout=3) as response:
        body = json.load(response)
    if body.get("status") != "ok" or not body.get("sales_rows"):
        raise RuntimeError("服务健康响应异常")
    return body


def _open_running_showcase(control: Path) -> bool:
    """再次双击时打开本项目已经就绪的实例，保留当前演示成果。"""
    if not control.parent.exists() or not _locked(control):
        return False
    url = f"http://{HOST}:{cfg.PORT}/"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url + "api/versions", timeout=5) as response:
            if (
                response.geturl() != url + "api/versions"
                or json.load(response).get("showcase") is not True
            ):
                return False
    except (OSError, ValueError, AttributeError):
        return False
    print(f"已在运行，请打开 {url} 。临时演示中的报告请在停服前导出。", flush=True)
    webbrowser.open(url)
    return True


def _check() -> bool:
    """返回是否存在待应用的迁移。检查期间不创建或升级数据库。"""
    from .verification.audit import BASEHASH

    print(
        f"{cfg.PROFILE} · Python {sys.version.split()[0]} · SQLite {sqlite3.sqlite_version} · 依赖版本通过"
    )
    print(
        f"数据库 {cfg.DB_FILE}\n上传 {cfg.UPLOAD_DIR}\n版本 {cfg.UPDATES_DIR}\n"
        f"教师资料 {cfg.RESEARCH_DIR}\n备份 {cfg.BACKUP_DIR}\n日志 {cfg.LOG_DIR}"
    )
    require_web_build(cfg.WEB_DIST)
    facts = json.loads((cfg.ROOT / "evidence/full/facts.json").read_text(encoding="utf-8"))
    for path, original, digest in (
        (cfg.SALES_FILE, cfg.DATA / "monthly_vehicle_sales.xlsx", BASEHASH),
        (cfg.SPECS_FILE, cfg.DATA / "autohome_vehicle_specs.csv", facts["clean"]["sha256"]),
    ):
        if not path.is_file() or not path.stat().st_size:
            raise FileNotFoundError(f"找不到有效数据文件：{path}")
        if path.resolve() == original.resolve() and file_sha256(path) != digest:
            raise ValueError(f"基线数据摘要不匹配：{path}")
    for file in (
        cfg.ROOT / "evidence/full/能源证据.csv",
        cfg.ROOT / "evidence/full/在售配置快照.jsonl.gz",
    ):
        if not file.is_file() or not file.stat().st_size:
            raise FileNotFoundError(file)
    migrator.verify_research_files(cfg.RESEARCH_DIR)
    print("五份教师工作簿和补证资料摘要校验通过")
    for folder in (
        cfg.DB_FILE.parent,
        cfg.UPLOAD_DIR,
        cfg.UPDATES_DIR,
        cfg.BACKUP_DIR,
        cfg.LOG_DIR,
    ):
        while not folder.exists():
            folder = folder.parent
        if not folder.is_dir() or not os.access(folder, os.W_OK):
            raise PermissionError(f"目录不可写：{folder}")
    pending, has_admin = _check_database()
    if not has_admin:
        print(
            f"尚无启用管理员，仍可游客浏览。请在服务停止时执行 python start.py init-admin --profile {cfg.PROFILE}"
        )
    with socket.socket() as sock:
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((HOST, cfg.PORT))
        except OSError as exc:
            raise RuntimeError(f"端口 {cfg.PORT} 不可用。可通过 --port 指定空闲端口") from exc
    print(f"{HOST}:{cfg.PORT} 可用", flush=True)
    return pending


def _check_database() -> tuple[bool, bool]:
    """在迁移和账号初始化前只读核实数据库路径及管理员状态。"""
    pending = False
    has_admin = False
    if cfg.DB_FILE.exists():
        if not cfg.DB_FILE.is_file() or not cfg.DB_FILE.stat().st_size:
            raise ValueError("数据库为空或路径异常，请核查后再启动")
        with closing(
            sqlite3.connect(cfg.DB_FILE.resolve().as_uri() + "?mode=ro", uri=True)
        ) as conn:
            if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValueError("SQLite quick_check 失败，请先检查备份")
            tables = {
                r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if not {"users", "forecast_runs"}.issubset(tables):
                raise ValueError("目标数据库缺少本项目核心表，请核实 NEV_DB_FILE")
            columns = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
            enabled = " AND is_active=1" if "is_active" in columns else ""
            has_admin = bool(
                conn.execute(
                    "SELECT 1 FROM users WHERE role='admin'" + enabled + " LIMIT 1"
                ).fetchone()
            )
            versions = set()
            if "schema_migrations" in tables:
                versions = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
            pending = any(
                p.name[:4] not in versions for p in migrator.MIGRATIONS_DIR.glob("[0-9]*.sql")
            )
        print("SQLite 检查通过" + ("，启动前将备份并迁移" if pending else ""))
    else:
        print("新环境，启动时初始化数据库")
    return pending, has_admin


def _init_admin() -> None:
    from fastapi import HTTPException

    from .services.auth_service import initialize_admin

    print(f"环境 {cfg.PROFILE} · 数据库 {cfg.DB_FILE.resolve()}。请在服务停止时初始化管理员。")
    pending, has_admin = _check_database()
    if has_admin:
        print("已有启用管理员，保留原账号，无需初始化。")
        return
    if not sys.stdin.isatty():
        raise ValueError("请在本机交互终端中运行 init-admin")
    username = input("新管理员用户名（3 至 24 位字母、数字或下划线） ").strip()
    with warnings.catch_warnings():
        # 终端不能关闭回显时，禁止 getpass 回退到可见输入。
        warnings.simplefilter("error", getpass.GetPassWarning)
        password = getpass.getpass("输入密码（至少 8 位） ")
        if getpass.getpass("再次输入密码 ") != password:
            raise ValueError("两次输入的密码不一致")
    if pending:
        _backup("pre_migration")
    migrator.run_migrations()
    try:
        initialize_admin(username, password)
    except HTTPException as exc:
        raise ValueError(exc.detail) from exc
    print("管理员已创建，可启动服务并登录。")


def _logging() -> None:
    cfg.LOG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    file_log = RotatingFileHandler(
        cfg.LOG_DIR / "server.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    logging.basicConfig(
        level=logging.DEBUG if cfg.PROFILE == "dev" else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[logging.StreamHandler(), file_log],
        force=True,
    )


def _backup(label: str) -> None:
    result = migrator.create_backup_bundle(label=label)
    print(f"整包校验通过 {result['bundle_dir']}", flush=True)


def _serve(no_browser: bool, control: Path) -> None:
    import uvicorn

    request = Path(str(control) + ".stop")
    request.unlink(missing_ok=True)
    _logging()
    try:
        if _check():
            _backup("pre_migration")
        # 使用实例而非 uvicorn.run，确保只启动一个进程，不读取外部 worker 数。
        config = uvicorn.Config(
            "backend.main:app",
            host=HOST,
            port=cfg.PORT,
            workers=1,
            log_config=None,
            access_log=False,
            proxy_headers=False,
        )
        server = uvicorn.Server(config)
        url = f"http://{HOST}:{cfg.PORT}"

        def watch():
            opened = no_browser
            while not server.should_exit:
                if request.exists():
                    server.should_exit = True
                    return
                if not opened and server.started:
                    opened = True
                    threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
                time.sleep(0.25)

        threading.Thread(target=watch, daemon=True).start()
        LOG.info("启动 %s %s，按 Ctrl+C 或运行 stop 命令退出", cfg.PROFILE, url)
        from .core import model_package

        with model_package.runtime() if cfg.is_desktop() else nullcontext():
            server.run()
        if not server.started:
            raise RuntimeError("服务启动失败，请查看 server.log")
    except Exception:
        LOG.exception("服务运行失败")
        raise
    finally:
        request.unlink(missing_ok=True)


def execute(args, *, showcase_db: Path | None = None) -> None:
    # 临时库路径每次不同，仅保留与端口绑定的锁和停服信号。
    control = cfg.STATE_DIR / f"instance-{cfg.PORT}" if cfg.PROFILE == "showcase" else cfg.DB_FILE
    if args.command == "health":
        print(json.dumps(_health(), ensure_ascii=False))
    elif args.command == "stop":
        _stop(control)
    elif args.command == "check":
        _check()
    elif args.command == "verify":
        data = migrator.verify_backup_bundle(args.bundle)
        print("校验通过", data["table_counts"])
    elif args.command == "drill":
        with tempfile.TemporaryDirectory(prefix="nev-drill-") as sandbox:
            restored = migrator.restore_backup_bundle(args.bundle, Path(sandbox) / "system.db")
            print("临时恢复通过", restored)
            applied = migrator.run_migrations(Path(sandbox) / "system.db")
            print("临时库迁移通过", applied)
    else:
        if (
            args.command == "start"
            and cfg.PROFILE == "showcase"
            and not args.no_browser
            and _open_running_showcase(control)
        ):
            return
        with instance_lock(control):
            if args.command == "start":
                if cfg.PROFILE == "showcase":
                    from .services.auth_service import initialize_showcase

                    if showcase_db != cfg.DB_FILE:
                        raise ValueError("答辩模式需要启动器分配独立临时库")
                    cfg.DB_FILE.touch(exist_ok=False)
                    migrator.run_migrations()
                    initialize_showcase()
                    cfg.DESKTOP_DB = showcase_db if getattr(args, "desktop", False) else None
                    print(
                        "点击「体验预测」即可进入，或点击「登录」选择角色。临时演示停服后清空，请提前导出报告。",
                        flush=True,
                    )
                    if cfg.is_desktop():
                        print(
                            "更新中心可调整或关闭自动检查。仅保留公开数据缓存、检查状态和更新计划。",
                            flush=True,
                        )
                _serve(args.no_browser, control)
            elif args.command == "init-admin":
                _init_admin()
            elif args.command == "backup":
                _backup("manual")
            elif args.command == "restore":
                migrator.verify_backup_bundle(args.bundle)
                if cfg.DB_FILE.exists():
                    _backup("pre_restore")
                elif any(
                    p.is_dir() and any(p.iterdir()) for p in (cfg.UPLOAD_DIR, cfg.UPDATES_DIR)
                ):
                    raise ValueError("目标库不存在但附件目录非空，请改用独立空目录")
                result = migrator.restore_backup_bundle(args.bundle)
                print("恢复完成", result)
