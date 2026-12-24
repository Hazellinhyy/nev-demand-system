"""HTTP 行为测试。每项测试独占数据库、会话、版本视图和上传目录。"""

import uuid

import pytest
from fastapi.testclient import TestClient

from backend.main import app


@pytest.fixture(autouse=True)
def client(isolated_local_db):
    return TestClient(app)


@pytest.fixture
def register_login(client):
    def login():
        username = "u_" + uuid.uuid4().hex[:10]
        password = "TestPass123"
        reg = client.post(
            "/api/auth/register", json={"username": username, "password": password}
        )
        assert reg.status_code == 200
        response = client.post(
            "/api/auth/login", json={"username": username, "password": password}
        )
        assert response.status_code == 200
        return response.json()["user"], {"Authorization": "Bearer " + response.json()["token"]}

    return login
