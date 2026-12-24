from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Optional
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from .core.config import FRONTEND, ROOT
from .core.version_context import version_scope_middleware

_app_instance: Optional[FastAPI] = None
_request_log = logging.getLogger("nev.requests")


async def _request_id(request: Request, call_next: RequestResponseEndpoint) -> Response:
    request.state.request_id = rid = uuid4().hex
    try:
        response = await call_next(request)
    except Exception:
        # 保持 Starlette 的默认 500 响应，避免异常文本或堆栈中的输入写入日志。
        response = PlainTextResponse("Internal Server Error", status_code=500)
    response.headers["X-Request-ID"] = rid
    if response.status_code >= 400:
        # 只取已注册的模板。未匹配的地址和静态资源名也可能带有敏感信息。
        route = getattr(request.scope.get("route"), "path", "<unmatched>")
        _request_log.log(
            logging.ERROR if response.status_code >= 500 else logging.WARNING,
            "request_id=%s status=%d route=%s", rid, response.status_code, route,
        )
    return response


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
    application.middleware("http")(_request_id)
    application.mount("/static", StaticFiles(directory=FRONTEND), name="static")

    dist = ROOT / "web" / "dist"
    has_web = (dist / "index.html").is_file()
    if has_web:
        application.mount("/web", StaticFiles(directory=dist, html=True), name="web")

    @application.get("/", include_in_schema=False)
    def index() -> FileResponse:
        if has_web and (dist / "index.html").is_file():
            return FileResponse(
                dist / "index.html", headers={"Cache-Control": "no-cache"}
            )
        return legacy()

    @application.get("/legacy", include_in_schema=False)
    def legacy() -> FileResponse:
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
