"""ASGI 入口。通过 uvicorn backend.main:app 启动单进程服务。"""

from .app import create_app

app = create_app()
