from __future__ import annotations

from contextvars import ContextVar

from starlette.responses import JSONResponse

ACTIVE: ContextVar[str] = ContextVar("active_version", default="baseline")


def get_active_version() -> str:
    """获取当前请求上下文的数据版本（'baseline' 或 'extended'）。"""
    return "extended" if ACTIVE.get() == "extended" else "baseline"


def is_extended_version() -> bool:
    """判断当前请求上下文是否为自动更新版（extended）。"""
    return ACTIVE.get() == "extended"


async def version_scope_middleware(request, call_next):
    """按请求头 X-NEV-Version 隔离多标签页的数据版本上下文，默认使用 baseline。"""
    values = request.headers.getlist("X-NEV-Version")
    if values and values not in (["baseline"], ["extended"]):
        return JSONResponse(
            {"detail": "数据版本无效或重复。请重新选择基准版本或最新发布版本。"},
            status_code=400,
        )
    flag = ACTIVE.set(values[0] if values else "baseline")
    try:
        return await call_next(request)
    finally:
        ACTIVE.reset(flag)
