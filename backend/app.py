from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .core.config import FRONTEND
from .core.version_context import version_scope_middleware

_app_instance: Optional[FastAPI] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    from . import update_center as _update_center

    _update_center.start_scheduler()
    try:
        yield
    finally:
        _update_center.stop_scheduler()


def _build_base_app() -> FastAPI:
    application = FastAPI(
        lifespan=lifespan,
        title="新能源汽车市场需求预测系统",
        version="6.0.0",
        description="基于月度车系销量与汽车之家配置数据",
    )
    application.middleware("http")(version_scope_middleware)
    application.mount("/static", StaticFiles(directory=FRONTEND), name="static")

    @application.get("/")
    def index():
        return FileResponse(FRONTEND / "index.html")

    return application


def get_app() -> FastAPI:
    """获取全局唯一的 FastAPI 实例（供各路由模块挂载，避免循环导入）。"""
    global _app_instance
    if _app_instance is None:
        _app_instance = _build_base_app()
    return _app_instance


def create_app() -> FastAPI:
    """应用工厂：初始化全局 FastAPI 实例并确保所有业务路由与数据库初始化完成。"""
    application = get_app()
    from . import main as _main  # noqa: F401

    return application


app = get_app()
