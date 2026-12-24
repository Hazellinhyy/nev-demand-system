from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from threading import Lock
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from .api.routers import ROUTERS
from .core.config import FRONTEND, ROOT
from .core.version_context import version_scope_middleware
from .services import scheduler_service
from .update_center import init_update_db

_lifecycle_lock = Lock()
_active_apps = 0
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
    """单进程内共享同一份销量视图和调度器，最后一个实例退出时才停止任务。"""
    global _active_apps
    with _lifecycle_lock:
        if not _active_apps:
            init_update_db()
            scheduler_service.start_scheduler_worker()
        _active_apps += 1
    try:
        yield
    finally:
        with _lifecycle_lock:
            _active_apps -= 1
            if not _active_apps:
                scheduler_service.stop_scheduler_worker()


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
        return FileResponse(FRONTEND / "index.html")

    @application.get("/legacy", include_in_schema=False)
    def legacy() -> FileResponse:
        return FileResponse(FRONTEND / "index.html")

    return application


def create_app() -> FastAPI:
    """每个实例仅装配一次路由。数据库与后台线程在 ASGI 启动时初始化。"""
    application = _build_base_app()
    for router in ROUTERS:
        application.include_router(router)
    return application
