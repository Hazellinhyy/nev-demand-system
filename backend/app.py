from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from threading import Lock
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from .api.routers import ROUTERS
from .core import config
from .core.database import is_database_busy
from .core.version_context import version_scope_middleware
from .core.web_build import require_web_build, web_build_issue
from .services import scheduler_service
from .services.update_worker import init_update_db

_lifecycle_lock = Lock()
_active_apps = 0
_request_log = logging.getLogger("nev.requests")


async def _request_id(request: Request, call_next: RequestResponseEndpoint) -> Response:
    request.state.request_id = rid = uuid4().hex
    failure = ""
    try:
        response = await call_next(request)
    except Exception as exc:
        # 仅关联程序里的调用位置，禁止写入异常正文、请求数据、文件路径或栈变量。
        location = ""
        frame = exc.__traceback__
        while frame:
            module = frame.tb_frame.f_globals.get("__name__", "")
            if module.startswith("backend."):
                location = f" at={module}:{frame.tb_lineno}"
            frame = frame.tb_next
        failure = f" error={type(exc).__name__}{location}"
        if is_database_busy(exc):
            response = JSONResponse(
                {"detail": "数据库繁忙，请稍后刷新确认操作结果，再决定是否重试。"},
                status_code=503,
                headers={"Retry-After": "3"},
            )
        else:
            response = PlainTextResponse("Internal Server Error", status_code=500)
    response.headers["X-Request-ID"] = rid
    if request.url.path.startswith("/api/"):
        # 业务 API 可能按会话和数据快照变化，浏览器不得复用注销前的响应。
        response.headers["Cache-Control"] = "private, no-store"
    if response.status_code >= 400:
        # 只取已注册的模板。未匹配的地址和静态资源名也可能带有敏感信息。
        route = getattr(request.scope.get("route"), "path", "<unmatched>")
        _request_log.log(
            logging.ERROR if response.status_code >= 500 else logging.WARNING,
            "request_id=%s status=%d route=%s%s",
            rid,
            response.status_code,
            route,
            failure,
        )
    return response


@asynccontextmanager
async def lifespan(app: FastAPI):
    """单进程内共享同一份销量视图和调度器，最后一个实例退出时才停止任务。"""
    global _active_apps
    require_web_build(app.state.web_dist)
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

    @application.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Pydantic 的校验错误可能包含完整原始输入，包括密码和未声明字段。
        if request.url.path.startswith(("/api/auth/", "/api/admin/users")):
            return JSONResponse(
                status_code=422,
                content={
                    "detail": [{"msg": "请检查账号、角色、状态或分页参数，不能提交空值或多余字段"}]
                },
            )
        # 只返回调用方定位字段所需的信息。原输入可能包含报告、来源地址或不可编码的非有限数值。
        problems = [
            {key: error[key] for key in ("type", "loc", "msg") if key in error}
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": problems})

    application.middleware("http")(version_scope_middleware)
    application.middleware("http")(_request_id)
    dist = application.state.web_dist = config.WEB_DIST

    @application.get("/", include_in_schema=False)
    @application.get("/web/", include_in_schema=False)
    @application.get("/web/index.html", include_in_schema=False)
    def index() -> Response:
        if issue := web_build_issue(dist):
            return PlainTextResponse(f"Vue 构建不可用。{issue}", status_code=503)
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

    application.mount("/web", StaticFiles(directory=dist, check_dir=False), name="web")
    return application


def create_app() -> FastAPI:
    """每个实例仅装配一次路由。数据库与后台线程在 ASGI 启动时初始化。"""
    application = _build_base_app()
    for router in ROUTERS:
        application.include_router(router)
    return application
