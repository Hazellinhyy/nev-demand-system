"""历史核验的路由、角色和下载契约。"""

from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from backend.api.dependencies import current_user
from backend.core.config import ROOT
from backend.main import app

HISTORY = "/api/update-center/history"


@pytest.mark.usefixtures("isolated_local_db")
def test_history_download_contract(monkeypatch):
    client = TestClient(app)
    for suffix in ("", "/clean", "/file/0", "/file/-1"):
        assert client.get(HISTORY + suffix).status_code == 401
    for role in ("viewer", "analyst", "admin"):
        monkeypatch.setitem(app.dependency_overrides, current_user, lambda: {"role": role})
        if role != "admin":
            for suffix in ("", "/clean", "/file/0", "/file/-1"):
                assert client.get(HISTORY + suffix).status_code == 403

    summary = client.get(HISTORY).json()
    assert summary["bundled"] and not summary["resume"]
    assert len(summary["files"]) == 21
    assert client.get(HISTORY + "/file/21").status_code == 404
    assert client.get(HISTORY + "/file/bad").status_code == 422
    assert client.get(HISTORY + "/clean").headers["content-type"] == "application/octet-stream"
    for idx, filename, folder in [
        (0, "质量异常.csv", ROOT / "evidence/full"),
        (-1, "00_全目录与历史年款核验.html", ROOT / "reports"),
    ]:
        response = client.get(f"{HISTORY}/file/{idx}")
        assert response.status_code == 200
        assert (
            response.headers["content-disposition"]
            == f"attachment; filename*=utf-8''{quote(filename)}"
        )
        assert response.headers["content-type"] == (
            "text/html; charset=utf-8" if idx == -1 else "application/octet-stream"
        )
        assert response.content == (folder / filename).read_bytes()


def test_history_files_follow_published_version(tmp_path, monkeypatch):
    from backend.core import config
    from backend.services import history_service as history

    published = tmp_path / "v15"
    published.mkdir()
    monkeypatch.setattr(history, "STORE", tmp_path)
    monkeypatch.setitem(app.dependency_overrides, current_user, lambda: {"role": "admin"})
    client = TestClient(app)
    pointer = tmp_path / "latest.txt"
    pointer.write_text("v15", encoding="ascii")
    assert history.current() == history.BASE_DIR
    (published / history.REPORT).write_bytes(b"<html>updated</html>")
    (published / history.CLEAN).write_bytes(b"new master")
    (published / history.FILES[0]).write_bytes(b"recent")
    assert client.get(HISTORY + "/file/-1").content == b"<html>updated</html>"
    assert client.get(HISTORY + "/file/0").content == b"recent"
    assert client.get(HISTORY + "/file/21").content == b"new master"
    assert history.download_path(1) == history.BASE_DIR / "能源证据.csv"
    assert history.download_path(18) == history.BASE_DIR / "历史存档_教师列.csv"
    original = tmp_path / "original.csv"
    original.write_bytes(b"frozen")
    monkeypatch.setattr(config, "SPECS_FILE", original)
    assert client.get(HISTORY + "/clean").content == b"frozen"
    pointer.write_text("../v15", encoding="ascii")
    assert history.current() == history.BASE_DIR
