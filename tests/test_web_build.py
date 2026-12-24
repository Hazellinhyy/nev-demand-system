"""Vue 构建完备性是服务启动的前置条件，独立运维命令不需要前端。"""

import json

import pytest
from fastapi.testclient import TestClient

from backend import app as application
from backend import cli as operations
from backend.core import config


@pytest.fixture
def dist(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WEB_DIST", tmp_path / "web" / "dist")
    build = tmp_path / "web" / "dist"
    (build / "assets").mkdir(parents=True)
    (build / ".vite").mkdir()
    (build / "index.html").write_text(
        '<div id="app"></div><script src="/web/assets/app.js?v=2" type="module"></script>'
        '<link href="./assets/app.css#build" rel="stylesheet">'
        '<link rel="modulepreload" href="/web/assets/vendor.js?x=1#static">',
        encoding="utf-8",
    )
    (build / ".vite/manifest.json").write_text(
        json.dumps(
            {
                "index.html": {
                    "file": "assets/app.js",
                    "css": ["assets/app.css"],
                    "dynamicImports": ["src/Market.vue"],
                    "isEntry": True,
                },
                "src/Market.vue": {"file": "assets/market.js", "css": ["assets/market.css"]},
            }
        ),
        encoding="utf-8",
    )
    for name in ("app.js", "app.css", "vendor.js", "market.js", "market.css"):
        (build / "assets" / name).write_bytes(b"/* compiled */")
    return build


@pytest.mark.parametrize(
    "file",
    [
        "index.html",
        "assets/app.js",
        "assets/app.css",
        "assets/vendor.js",
        "assets/market.js",
        "assets/market.css",
        ".vite/manifest.json",
    ],
)
def test_incomplete_build_is_never_served(dist, file, monkeypatch):
    (dist / file).unlink()
    monkeypatch.setattr(application, "init_update_db", lambda: pytest.fail("不能提前迁移"))

    def startup():
        with TestClient(application.create_app()):
            pytest.fail("构建损坏时不应启动")

    for check in (operations._check, startup):
        with pytest.raises(RuntimeError, match="npm ci.*npm run build") as exc:
            check()
        assert file in str(exc.value)
    assert TestClient(application.create_app()).get("/").status_code == 503


@pytest.mark.parametrize(
    "html",
    [
        b"",
        b"\xff",
        b"<html>no app</html>",
        b'<div id="app"></div>',
        b'<div id="app"></div><script type="module" src="../outside.js"></script>',
    ],
)
def test_invalid_vue_entry(dist, html):
    (dist / "index.html").write_bytes(html)
    client = TestClient(application.create_app())
    assert client.get("/").status_code == 503
    assert client.get("/web/index.html").status_code == 503


def test_asset_lost_after_startup(dist):
    client = TestClient(application.create_app())
    entry = (dist / "index.html").read_bytes()
    assert client.get("/").content == client.get("/web/").content == entry
    (dist / "assets/app.css").write_bytes(b"")
    assert client.get("/").status_code == 503
    assert client.get("/web/").status_code == 503


def test_missing_dist_rejected_before_database_initialization(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WEB_DIST", tmp_path / "missing")
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "test.db")
    with pytest.raises(RuntimeError, match="web/dist"):
        operations._check()
    with pytest.raises(RuntimeError, match="web/dist"), TestClient(application.create_app()):
        pytest.fail("不能启动")
    assert not config.DB_FILE.exists()


@pytest.mark.parametrize("bad", ["{", "[]", '{"index.html": {"isEntry": true, "file": "old.js"}}'])
def test_manifest_must_match_the_entry(dist, bad):
    (dist / ".vite/manifest.json").write_text(bad, encoding="utf-8")
    client = TestClient(application.create_app())
    assert client.get("/").status_code == 503
    assert client.get("/web/").status_code == 503


def test_bundled_vue_build_is_complete():
    from backend.core.web_build import web_build_issue

    assert web_build_issue(config.ROOT / "web" / "dist") is None
