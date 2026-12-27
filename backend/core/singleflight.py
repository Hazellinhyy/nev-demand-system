"""进程内合并同步函数的同键并发调用，完成后不保留结果。"""

from __future__ import annotations

from concurrent.futures import Future
from functools import wraps
from threading import Lock, get_ident
from typing import Callable, Mapping, ParamSpec, Protocol, TypeVar, overload

P = ParamSpec("P")
R = TypeVar("R")


R_co = TypeVar("R_co", covariant=True)
Info = TypeVar("Info", covariant=True)


class CachedCall(Protocol[P, R_co, Info]):
    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> R_co: ...
    def cache_clear(self) -> None: ...
    def cache_info(self) -> Info: ...
    def cache_parameters(self) -> Mapping[str, object]: ...


@overload
def singleflight(function: CachedCall[P, R, Info]) -> CachedCall[P, R, Info]: ...


@overload
def singleflight(function: Callable[P, R]) -> Callable[P, R]: ...


def singleflight(function: Callable[P, R]) -> Callable[P, R]:
    """参数须可哈希且包含全部计算条件，返回值供并发调用者共享，应视作只读。

    如需缓存成功结果，放在 @lru_cache 上方，确保唤醒等待者时已写入缓存。
    每个被装饰函数独立分组。参数类型、传参方式及关键字顺序参与分组。
    """
    lock = Lock()
    active: dict[tuple, tuple[int, Future[R]]] = {}

    @wraps(function)
    def call(*args: P.args, **kwargs: P.kwargs) -> R:
        key = (
            tuple((type(v), v) for v in args),
            tuple((name, type(v), v) for name, v in kwargs.items()),
        )
        owner = get_ident()
        with lock:
            pending = active.get(key)
            if pending is None:
                future: Future[R] = Future()
                active[key] = owner, future
            else:
                future = pending[1]
        if pending is not None:
            if pending[0] == owner:
                raise RuntimeError("同一线程不能递归等待同键计算")
            return future.result()

        # 计算和等待均在锁外，不同版本或训练窗口可以并行运行。
        try:
            result = function(*args, **kwargs)
        except BaseException as exc:
            # 中断也要通知全部等待者。先移除本次任务，允许后续请求重新尝试。
            with lock:
                del active[key]
            future.set_exception(exc)
            raise
        with lock:
            del active[key]
        future.set_result(result)
        return result

    for name in ("cache_clear", "cache_info", "cache_parameters"):
        if hasattr(function, name):
            setattr(call, name, getattr(function, name))
    return call
