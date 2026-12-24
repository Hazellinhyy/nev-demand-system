"""阶段十一的所有写操作仅落在 pytest 临时目录。"""

import asyncio
import hashlib
import json
import os
import shutil
import socket
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from backend import operations
from backend.db import migrator


def _write(file: Path, text: str) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def _sha(file: Path) -> str:
    return hashlib.sha256(file.read_bytes()).hexdigest()


def _manifest(bundle: Path, mutate) -> None:
    info = bundle / "manifest.json"
    meta = json.loads(info.read_text(encoding="utf-8"))
    mutate(meta)
    _write(info, json.dumps(meta))
    _write(bundle / "manifest.sha256", _sha(info))


@pytest.fixture
def source(tmp_path):
    src = tmp_path / "source"
    db = src / "system.db"
    migrator.run_migrations(db)
    attachment = src / "uploads/teacher.xlsx"
    _write(attachment, "上传归档")
    _write(src / "uploads/proof/1.html", "来源凭据")
    _write(src / "updates/full/v1/month.json", '{"revision": 2}')
    shutil.copytree(operations.cfg.ROOT / "data/research", src / "research")
    with closing(sqlite3.connect(db)) as c:
        c.execute("""INSERT INTO users(username,password_hash,salt,role,created_at)
                     VALUES('admin','test','test','admin','2026-12-23')""")
        c.execute("""INSERT INTO datasets
            (original_name,stored_name,file_type,size_bytes,uploaded_by,uploaded_at,sha256)
            VALUES('t.xlsx','teacher.xlsx','.xlsx',?,1,'2026-12-23',?)""",
                  (attachment.stat().st_size, _sha(attachment)))
        payload = '{"revision":2,"features":[1,3,6]}'
        c.execute("""INSERT INTO research_releases (digest,created,actor,task_id,payload)
             VALUES(?,'2026-12-23','admin',1,?)""", (hashlib.sha256(payload.encode()).hexdigest(), payload))
        config = dict(kind="rolling", snapshot_schema=1,
                      snapshot_digest=hashlib.sha256(b'{"test":[12]}').hexdigest())
        result = dict(research={"test": [12]}, config=config, metrics={})
        c.execute("""INSERT INTO forecast_runs
            (user_id,vehicle,horizon,algorithm,result_json,created_at,status,config_json,metrics_json)
            VALUES(1,'零跑C11',6,'朴素',?,'2026-12-23','published',?,'{}')""",
                  (json.dumps(result), json.dumps(config)))
        c.commit()
    return dict(db_path=db, upload_dir=src / "uploads", updates_dir=src / "updates",
                research_dir=src / "research", backup_root=tmp_path / "backups")


@pytest.fixture
def bundle(source):
    return Path(migrator.create_backup_bundle(**source)["bundle_dir"])


def test_backup_rollback_drill(tmp_path, bundle, source):
    restored = tmp_path / "restored"
    db = restored / "system.db"
    _write(restored / "uploads/obsolete.csv", "old")
    result = migrator.restore_backup_bundle(bundle, db)
    assert result["table_counts"] == migrator.collect_table_counts(source["db_path"])
    assert result["table_counts"]["research_releases"] == 1
    assert result["restored_uploads"] == 2
    assert result["restored_research"] >= 7
    assert not (restored / "uploads/obsolete.csv").exists()
    for path in ("uploads/proof/1.html", "research/supplements.json", "updates/full/v1/month.json"):
        assert _sha(restored / path) == _sha(bundle / path)
    assert migrator.run_migrations(db) == []
    with closing(sqlite3.connect(db)) as c:
        assert json.loads(c.execute("SELECT payload FROM research_releases").fetchone()[0])["revision"] == 2
        assert json.loads(c.execute("SELECT result_json FROM forecast_runs").fetchone()[0])["research"]["test"] == [12]


def test_restored_report_without_network(tmp_path, bundle, monkeypatch):
    from backend import main  # noqa: F401  先按实际入口装配依赖，仅使用 conftest 临时库
    from backend.repositories.experiment_repository import search_experiment_runs
    from backend.services.report_service import saved_markdown_response

    def refuse_network(*args, **kwargs):
        pytest.fail("离线报告不应连接网络")

    monkeypatch.setattr(socket.socket, "connect", refuse_network)
    db = tmp_path / "offline/system.db"
    migrator.restore_backup_bundle(bundle, db)
    with closing(sqlite3.connect(db)) as c:
        c.row_factory = sqlite3.Row
        rows = search_experiment_runs({"role": "viewer"}, run_id=1, conn=c)
    run = rows["items"][0]
    assert not run["summary_only"] and run["result"]["research"]["test"] == [12]

    async def read_report():
        return b"".join([chunk async for chunk in saved_markdown_response(run).body_iterator])

    report = asyncio.run(read_report()).decode("utf-8-sig")
    assert "零跑C11" in report and "原始快照" in report


@pytest.mark.parametrize("problem", [
    "missing_upload", "hash", "missing_research", "db_hash", "counts", "traversal",
    "unlisted", "missed_reference", "protected_seed", "sidecar", "manifest_hash"
])
def test_restore_preserves_target_on_invalid_bundle(tmp_path, bundle, problem):
    target = tmp_path / "target"
    db = target / "system.db"
    migrator.run_migrations(db)
    digest = _sha(db)
    attachment = target / "uploads/old.csv"
    _write(attachment, "old")
    if problem == "missing_upload":
        (bundle / "uploads/teacher.xlsx").unlink()
    elif problem == "hash":
        _write(bundle / "updates/full/v1/month.json", "changed")
    elif problem == "missing_research":
        (bundle / "research/supplements.json").unlink()
    elif problem == "db_hash":
        _write(bundle / "system.db", "bad")
    elif problem == "counts":
        _manifest(bundle, lambda m: m["table_counts"].update(users=200))
    elif problem == "traversal":
        _manifest(bundle, lambda m: m["uploads"][0].update(name="../evil.csv"))
    elif problem == "unlisted":
        _write(bundle / "uploads/extra", "unlisted")
    elif problem == "missed_reference":
        (bundle / "uploads/teacher.xlsx").unlink()
        _manifest(bundle, lambda m: m.update(uploads=[x for x in m["uploads"] if x["name"] != "teacher.xlsx"]))
    elif problem == "protected_seed":
        _write(target / "research/supplements.json", "local")
    elif problem == "sidecar":
        _write(target / "system.db-wal", "wal")
    elif problem == "manifest_hash":
        _write(bundle / "manifest.sha256", "bad")
    with pytest.raises(ValueError):
        migrator.restore_backup_bundle(bundle, db)
    assert _sha(db) == digest
    assert attachment.read_text() == "old"
    assert not (target / "evil.csv").exists()


def test_restore_switch_error_reverts_all_files(tmp_path, bundle, monkeypatch):
    target = tmp_path / "target"
    db = target / "system.db"
    migrator.run_migrations(db)
    digest = _sha(db)
    _write(target / "uploads/before", "old")
    replace = os.replace

    def fault(src, dst):
        if Path(src).name == "new" and Path(dst) == db:
            raise OSError("模拟数据库替换失败")
        replace(src, dst)

    monkeypatch.setattr(migrator.os, "replace", fault)
    with pytest.raises(OSError, match="模拟"):
        migrator.restore_backup_bundle(bundle, db)
    assert _sha(db) == digest
    assert (target / "uploads/before").read_text() == "old"
    assert not (target / "research").exists()
    assert not (target / "updates").exists()


def test_incomplete_source_is_not_published(source):
    (source["upload_dir"] / "teacher.xlsx").unlink()
    with pytest.raises(ValueError, match="上传文件缺失"):
        migrator.create_backup_bundle(**source)
    assert not list(source["backup_root"].iterdir())


@pytest.mark.parametrize("defect", [
    "missing_folder", "missing_list", "malformed", "missing_entry", "bad_workbook", "bad_supplement",
])
def test_research_source_must_be_complete_before_check_and_backup(source, defect, monkeypatch):
    folder = source["research_dir"]
    info = folder / "manifest.json"
    workbook = next(folder.glob("*.xlsx"))
    if defect == "missing_folder":
        shutil.rmtree(folder)
    elif defect == "missing_list":
        info.unlink()
    elif defect == "malformed":
        _write(info, "{")
    elif defect == "missing_entry":
        items = json.loads(info.read_text(encoding="utf-8"))
        del items[workbook.name]
        workbook.unlink()
        _write(info, json.dumps(items))
    elif defect == "bad_workbook":
        _write(workbook, "损坏原件")
    else:
        _write(folder / "supplements.json", "[]")
    monkeypatch.setattr(operations.cfg, "RESEARCH_DIR", folder)
    monkeypatch.setattr(operations.cfg, "DB_FILE", source["db_path"])
    before = _sha(source["db_path"])
    with pytest.raises(ValueError, match="教师|研究资料"):
        operations._check()
    with pytest.raises(ValueError, match="教师|研究资料"):
        migrator.create_backup_bundle(**source)
    assert not list(source["backup_root"].iterdir())
    assert _sha(source["db_path"]) == before


def test_new_database_cannot_downgrade_to_legacy_bundle(bundle, tmp_path):
    _manifest(bundle, lambda m: (m.pop("format_version"), m.pop("research")))
    (bundle / "manifest.sha256").unlink()
    shutil.rmtree(bundle / "research")
    destination = tmp_path / "restore/system.db"
    with pytest.raises(ValueError, match="版本异常"):
        migrator.restore_backup_bundle(bundle, destination)
    assert not destination.exists()


@pytest.mark.parametrize("sql", [
    """UPDATE research_releases SET payload='{"revision":3}'""",
    """UPDATE forecast_runs SET result_json='{"research":{"test":[23]}}'""",
])
def test_backup_verifies_digests_recorded_before_backup(source, sql):
    with closing(sqlite3.connect(source["db_path"])) as c:
        c.execute(sql)
        c.commit()
        assert c.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    with pytest.raises(ValueError, match="摘要不匹配"):
        migrator.create_backup_bundle(**source)
    assert not list(source["backup_root"].iterdir())


def test_legacy_upgrade_and_backup(tmp_path):
    db = tmp_path / "old.db"
    with closing(sqlite3.connect(db)) as c:
        c.executescript((migrator.MIGRATIONS_DIR / "0001_initial_schema.sql").read_text(encoding="utf-8"))
        c.execute("""INSERT INTO users(username,password_hash,salt,role,created_at)
                     VALUES('original','test','test','user','2026-01-01')""")
        c.commit()
    bundle = Path(migrator.create_backup_bundle(
        db_path=db, upload_dir=tmp_path / "uploads", updates_dir=tmp_path / "updates",
        backup_root=tmp_path / "backups", research_dir=tmp_path / "research",
    )["bundle_dir"])
    _manifest(bundle, lambda m: (m.pop("format_version"), m.pop("research")))
    (bundle / "manifest.sha256").unlink()
    new = tmp_path / "new/system.db"
    migrator.restore_backup_bundle(bundle, new)
    assert migrator.run_migrations(new)
    assert migrator.run_migrations(new) == []
    with closing(sqlite3.connect(new)) as c:
        assert c.execute("SELECT username,role FROM users").fetchall() == [("original", "viewer")]
        assert c.execute("SELECT COUNT(*) FROM research_releases").fetchone() == (0,)


def test_environment_check_port_and_single_instance(tmp_path, monkeypatch):
    db = tmp_path / "new.db"
    monkeypatch.setattr(operations.cfg, "DB_FILE", db)
    with operations.instance_lock(db):
        assert operations._locked(db)
        with pytest.raises(BlockingIOError):
            with operations.instance_lock(db):
                pytest.fail("并发运行")
    assert not operations._locked(db)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        monkeypatch.setattr(operations.cfg, "PORT", sock.getsockname()[1])
        with pytest.raises(RuntimeError, match="端口"):
            operations._check()
    assert not operations._check()
    assert not db.exists()
