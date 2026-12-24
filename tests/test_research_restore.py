"""在隔离库中经真实研究接口保存、恢复、离线下载和重跑两类实验。"""

import hashlib
import shutil
import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.core import config
from backend.db import migrator
from backend.main import app
from backend.services import auth_service, research_assets, research_collection


def _json(response):
    assert response.status_code == 200, response.text[:400]
    return response.json()


def _select(monkeypatch, directory):
    db = directory / "system.db"
    uploads = directory / "archives"
    research = directory / "research"
    monkeypatch.setenv("NEV_DB_FILE", str(db))
    monkeypatch.setenv("NEV_UPLOAD_DIR", str(uploads))
    monkeypatch.setenv("NEV_RESEARCH_DIR", str(research))
    monkeypatch.setattr(config, "DB_FILE", db)
    monkeypatch.setattr(config, "UPLOAD_DIR", uploads)
    monkeypatch.setattr(research_assets, "RESEARCH_DIR", research)
    return db, uploads, research


def test_offline_research_snapshot_roundtrip(tmp_path, monkeypatch, seed_db):
    src, dst = tmp_path / "source", tmp_path / "restore"
    db, uploads, research = _select(monkeypatch, src)
    shutil.copytree(config.ROOT / "data/research", research)
    migrator.run_migrations(db)

    def block_network(*args, **kwargs):
        pytest.fail("归档和重跑必须可以离线完成")

    monkeypatch.setattr(socket.socket, "connect", block_network)
    api = TestClient(app, headers={"X-NEV-Version": "extended"})
    credentials = {"username": "restore_admin", "password": "test-session-only"}
    assert auth_service.initialize_admin(**credentials)["role"] == "admin"
    auth = _json(api.post("/api/auth/login", json=credentials))
    api.headers["Authorization"] = "Bearer " + auth["token"]
    by_id = {}
    for file in sorted(research.glob("*.xlsx")):
        content = file.read_bytes()
        upload = _json(api.post("/api/datasets/upload", files={"file": (file.name, content)}))
        assert upload["sha256"] == hashlib.sha256(content).hexdigest()
        did = upload["id"]
        by_id[did] = upload["sha256"]
        _json(api.patch(f"/api/admin/datasets/{did}/review", json={"decision": "approve"}))
    assert len(by_id) == 5 and len(list(uploads.iterdir())) == 5
    first = _json(api.post("/api/research/sync"))["release_id"]

    # 模拟一篇月报补足发布时间，形成独立批次，HTTP 传输不访问外网。
    async def article(url):
        return (
            "<html><head><title>2026年9月动力电池信息</title>"
            '<meta property="article:published_time" content="2026-10-15">'
            "</head><body>9月，国内动力电池装车量87.2GWh，"
            "磷酸铁锂电池装车量74.5GWh，三元电池装车量12.3GWh。</body></html>"
        ).encode()

    monkeypatch.setattr(research_collection, "_fetch", article)
    update = _json(
        api.post(
            "/api/research/collect",
            json={
                "base_id": first,
                "domain": "battery",
                "month": "2026-09",
                "url": "https://www.ne-time.cn/web/article/40018",
            },
        )
    )
    second = update["release_id"]
    assert second != first
    params = {"release_id": second}
    overview = _json(api.get("/api/research/overview", params=params))
    reports = {}
    for book in overview["books"]:
        kind = book["kind"]
        if kind == "rolling" and book["vehicle"] != "零跑C11":
            continue
        result = _json(
            api.post(
                f"/api/research/{kind}",
                json={
                    **params,
                    "book": book["key"],
                    "save": True,
                },
            )
        )
        path = f"/api/forecast-runs/{result['id']}"
        record = _json(api.get(path))
        inputs = record["result"]["research"]["inputs"]
        assert inputs["release_id"] == second
        if kind == "rolling":
            assert inputs["events"]
        else:
            assert any(m["sources"].get("battery") for m in inputs["months"])
        reports[path] = (record, api.get(path + "/report.md").raise_for_status().content)
    assert len(reports) == 2
    manifest = migrator.create_backup_bundle(
        db_path=db,
        upload_dir=uploads,
        updates_dir=src / "updates",
        research_dir=research,
        backup_root=tmp_path / "backups",
    )
    bundle = Path(manifest["bundle_dir"])
    target, archives, restored_research = _select(monkeypatch, dst)
    result = migrator.restore_backup_bundle(
        bundle, target, archives, dst / "updates", restored_research
    )
    assert result["table_counts"]["research_releases"] == 2
    assert result["table_counts"]["research_sources"] == 1
    assert result["table_counts"]["forecast_runs"] == 2
    assert result["restored_uploads"] == 5
    assert migrator.run_migrations(target) == []
    # 移走源目录，防止恢复过程意外引用演练源文件。
    src.rename(tmp_path / "original-unavailable")
    api.headers["Authorization"] = (
        "Bearer " + _json(api.post("/api/auth/login", json=credentials))["token"]
    )
    for did, digest in by_id.items():
        assert _json(api.get(f"/api/datasets/{did}"))["sha256"] == digest
    assert _json(api.get("/api/research/overview", params=params))["digest"] == overview["digest"]
    api.headers["X-NEV-Version"] = "baseline"
    for path, (record, original) in reports.items():
        assert _json(api.get(path)) == record
        assert api.get(path + "/report.md").raise_for_status().content == original
        child_id = _json(api.post(path + "/rerun"))["id"]
        child = _json(api.get(f"/api/forecast-runs/{child_id}"))
        assert child["parent_id"] == record["id"] and child_id != record["id"]
        assert child["config"]["input_digest"] == record["config"]["input_digest"]
        assert child["metrics"] == record["metrics"]
        assert _json(api.get(path)) == record

    previous = hashlib.sha256(target.read_bytes()).hexdigest()
    next((bundle / "uploads").glob("*.xlsx")).unlink()
    with pytest.raises(ValueError, match="uploads"):
        migrator.restore_backup_bundle(bundle, target, archives, dst / "updates", restored_research)
    assert hashlib.sha256(target.read_bytes()).hexdigest() == previous
