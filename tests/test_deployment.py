"""部署、备份和恢复测试仅在临时目录中写入。"""

import asyncio
import hashlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from backend import cli as operations
from backend.db import migrator


def _write(file: Path, text: str) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def test_fresh_launcher_creates_runnable_interpreter(tmp_path, monkeypatch):
    # 仅测试首次创建解释器与 pip 引导，在空目录中禁止联网安装项目依赖。
    import start as launcher

    script = tmp_path / "start.py"
    shutil.copyfile(operations.cfg.ROOT / "start.py", script)
    for filename in ("requirements.txt", "requirements-optional.txt"):
        _write(tmp_path / filename, "")
    venv = tmp_path / ".venv"
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if os.name != "nt":
        python.parent.mkdir(parents=True, exist_ok=True)
        (python.parent / "python3.99").symlink_to("/nonexistent/python3.99")
        python.symlink_to("python3.99")
    env = {**os.environ, "PIP_NO_INDEX": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1"}
    subprocess.run([sys.executable, str(script), "install"], cwd=tmp_path, env=env, check=True)
    if os.name != "nt":
        assert python.is_symlink() and python.is_file()
    prefix = subprocess.check_output(
        [python, "-I", "-c", "import pip, sys; print(sys.prefix)"], text=True
    )
    assert Path(prefix.strip()).resolve() == venv.resolve()
    assert launcher._missing("requirements.txt") == []
    monkeypatch.setattr(
        launcher.importlib,
        "import_module",
        lambda name: (_ for _ in ()).throw(ImportError(name)) if name == "fastapi" else None,
    )
    assert any(line.startswith("fastapi") for line in launcher._missing("requirements.txt"))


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
        c.execute(
            """INSERT INTO datasets
            (original_name,stored_name,file_type,size_bytes,uploaded_by,uploaded_at,sha256)
            VALUES('t.xlsx','teacher.xlsx','.xlsx',?,1,'2026-12-23',?)""",
            (attachment.stat().st_size, _sha(attachment)),
        )
        payload = '{"revision":2,"features":[1,3,6]}'
        c.execute(
            """INSERT INTO research_releases (digest,created,actor,task_id,payload)
             VALUES(?,'2026-12-23','admin',1,?)""",
            (hashlib.sha256(payload.encode()).hexdigest(), payload),
        )
        config = dict(
            kind="rolling",
            snapshot_schema=1,
            snapshot_digest=hashlib.sha256(b'{"test":[12]}').hexdigest(),
        )
        result = dict(research={"test": [12]}, config=config, metrics={})
        c.execute(
            """INSERT INTO forecast_runs
            (user_id,vehicle,horizon,algorithm,result_json,created_at,status,config_json,metrics_json)
            VALUES(1,'零跑C11',6,'朴素',?,'2026-12-23','published',?,'{}')""",
            (json.dumps(result), json.dumps(config)),
        )
        c.commit()
    return dict(
        db_path=db,
        upload_dir=src / "uploads",
        updates_dir=src / "updates",
        research_dir=src / "research",
        backup_root=tmp_path / "backups",
    )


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
        assert (
            json.loads(c.execute("SELECT payload FROM research_releases").fetchone()[0])["revision"]
            == 2
        )
        assert json.loads(c.execute("SELECT result_json FROM forecast_runs").fetchone()[0])[
            "research"
        ]["test"] == [12]


def test_restored_report_without_network(tmp_path, bundle, monkeypatch):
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


@pytest.mark.parametrize(
    "problem",
    [
        "missing_upload",
        "hash",
        "missing_research",
        "db_hash",
        "counts",
        "traversal",
        "unlisted",
        "missed_reference",
        "protected_seed",
        "sidecar",
        "manifest_hash",
    ],
)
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
        _manifest(
            bundle,
            lambda m: m.update(uploads=[x for x in m["uploads"] if x["name"] != "teacher.xlsx"]),
        )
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


@pytest.mark.parametrize(
    "defect",
    [
        "missing_folder",
        "missing_list",
        "malformed",
        "missing_entry",
        "bad_workbook",
        "bad_supplement",
    ],
)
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


@pytest.mark.parametrize(
    "sql",
    [
        """UPDATE research_releases SET payload='{"revision":3}'""",
        """UPDATE forecast_runs SET result_json='{"research":{"test":[23]}}'""",
    ],
)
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
        c.executescript(
            (migrator.MIGRATIONS_DIR / "0001_initial_schema.sql").read_text(encoding="utf-8")
        )
        c.execute("""INSERT INTO users(username,password_hash,salt,role,created_at)
                     VALUES('original','test','test','user','2026-01-01')""")
        c.commit()
    bundle = Path(
        migrator.create_backup_bundle(
            db_path=db,
            upload_dir=tmp_path / "uploads",
            updates_dir=tmp_path / "updates",
            backup_root=tmp_path / "backups",
            research_dir=tmp_path / "research",
        )["bundle_dir"]
    )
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


def test_task_link_backup_and_drill(source, tmp_path):
    with closing(sqlite3.connect(source["db_path"])) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT INTO ev_runs(id, kind, state) VALUES(11,'both','失败')")
        db.execute(
            "INSERT INTO ev_runs(id, kind, state, parent_task_id) VALUES(12,'both','完成',11)"
        )
        db.execute("INSERT INTO ev_snapshots(month, task_id, body) VALUES('2026-11',12,'{}')")
        db.execute("INSERT INTO ah_pages(sid, task_id) VALUES('123',12)")
    bundle = Path(migrator.create_backup_bundle(**source)["bundle_dir"])
    meta = migrator.verify_backup_bundle(bundle)
    assert meta["task_links"] == {"ev_runs": 1, "ev_snapshots": 1, "ah_pages": 1}
    target = tmp_path / "isolated" / "system.db"
    migrator.restore_backup_bundle(bundle, target)
    with closing(sqlite3.connect(target)) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute(
            "SELECT r.parent_task_id,r.id,s.month,p.sid FROM ev_runs r "
            "JOIN ev_snapshots s ON r.id=s.task_id JOIN ah_pages p ON r.id=p.task_id"
        ).fetchall() == [(11, 12, "2026-11", "123")]
    assert migrator.run_migrations(target) == []
    _manifest(bundle, lambda m: m["task_links"].update(ev_runs=0))
    with pytest.raises(ValueError, match="任务关联"):
        migrator.verify_backup_bundle(bundle)


def test_orphan_task_snapshot_cannot_be_backed_up(source):
    with closing(sqlite3.connect(source["db_path"])) as db, db:
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("INSERT INTO ev_snapshots(month, task_id) VALUES('2026-11',999)")
    with pytest.raises(ValueError, match="无效的任务关联"):
        migrator.create_backup_bundle(**source)


def test_upgrade_0005_rollback_and_restore(tmp_path, monkeypatch):
    folder = tmp_path / "migrations"
    folder.mkdir()
    db = tmp_path / "original.db"
    for sql in migrator.MIGRATIONS_DIR.glob("000[1-5]_*.sql"):
        shutil.copyfile(sql, folder / sql.name)
    with monkeypatch.context() as old:
        old.setattr(migrator, "MIGRATIONS_DIR", folder)
        assert len(migrator.run_migrations(db)) == 5
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT INTO ev_runs(id,kind,actor,started,state) VALUES(1,'specs','test','t','失败')"
            )
            conn.execute("INSERT INTO ev_snapshots(origin,created,body) VALUES('test','t','old')")
            conn.execute("INSERT INTO ah_pages(actor,ts,body) VALUES('test','t','old')")
        old_backup = migrator.create_backup_bundle(
            db_path=db,
            upload_dir=tmp_path / "uploads",
            updates_dir=tmp_path / "updates",
            backup_root=tmp_path / "backups",
            research_dir=operations.cfg.RESEARCH_DIR,
        )
        bundle = Path(old_backup["bundle_dir"])
        _manifest(bundle, lambda m: m.pop("task_links"))
        migrator.verify_backup_bundle(bundle)
        (folder / "0006_invalid.sql").write_text(
            "ALTER TABLE ev_runs ADD COLUMN params_json TEXT; INSERT INTO missing VALUES(1);"
        )
        with pytest.raises(sqlite3.OperationalError, match="missing"):
            migrator.run_migrations(db)
        with closing(sqlite3.connect(db)) as conn:
            assert "params_json" not in {
                row[1] for row in conn.execute("PRAGMA table_info(ev_runs)")
            }
            assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone() == (5,)
    restored = tmp_path / "restored/system.db"
    migrator.restore_backup_bundle(bundle, restored)
    assert migrator.run_migrations(restored) == [
        "0006_task_provenance.sql",
        "0007_user_access.sql",
        "0008_update_mode.sql",
    ]
    assert migrator.run_migrations(restored) == []
    with closing(sqlite3.connect(restored)) as conn:
        assert conn.execute("SELECT kind,params_json FROM ev_runs").fetchall() == [("specs", None)]
        for table in ("ah_pages", "ev_snapshots"):
            assert conn.execute(f"SELECT body,task_id FROM {table}").fetchall() == [("old", None)]
            assert f"{table}_task" in {r[1] for r in conn.execute(f"PRAGMA index_list({table})")}


def test_init_admin_command_stopped_service_only(tmp_path, monkeypatch, capsys):
    import getpass
    from argparse import Namespace

    db = tmp_path / "local.db"
    monkeypatch.setattr(operations.cfg, "DB_FILE", db)
    args = Namespace(command="init-admin")
    with operations.instance_lock(db), pytest.raises(BlockingIOError):
        operations.execute(args)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "local_admin")
    values = iter(["temporary-one", "temporary-two", "temporary-one", "temporary-one"])
    monkeypatch.setattr(getpass, "getpass", lambda prompt: next(values))
    with pytest.raises(ValueError, match="两次"):
        operations.execute(args)
    operations.execute(args)
    operations.execute(args)
    text = capsys.readouterr().out
    assert str(db) in text and "已有启用管理员" in text and "temporary" not in text
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute(
            "SELECT username,role,must_change_password,last_login_at FROM users"
        ).fetchall() == [("local_admin", "admin", 0, None)]
        assert conn.execute("SELECT action FROM audit_logs").fetchall() == [("user.init_admin",)]


def test_upgrade_0006_preserves_accounts_and_ownership(tmp_path, monkeypatch):
    folder = tmp_path / "migrations"
    folder.mkdir()
    db = tmp_path / "prior.db"
    for sql in migrator.MIGRATIONS_DIR.glob("000[1-6]_*.sql"):
        shutil.copyfile(sql, folder / sql.name)
    with monkeypatch.context() as old:
        old.setattr(migrator, "MIGRATIONS_DIR", folder)
        assert len(migrator.run_migrations(db)) == 6
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.executescript("""
            INSERT INTO users(id,username,role,is_active,password_hash,salt,created_at)
             VALUES(9,'before','admin',1,'hash','salt','2026'),(10,'paused','viewer',0,'other','s','2026');
            INSERT INTO forecast_runs(user_id,vehicle,horizon,algorithm,result_json,created_at)
             VALUES(10,'Model Y',5,'saved','{}','2026');
            INSERT INTO datasets(uploaded_by,original_name,stored_name,file_type,size_bytes,uploaded_at)
             VALUES(10,'rows.csv','rows.csv','csv',2,'2026');
        """)
    _write(tmp_path / "uploads" / "rows.csv", "aa")
    kwargs = dict(
        db_path=db,
        upload_dir=tmp_path / "uploads",
        updates_dir=tmp_path / "updates",
        backup_root=tmp_path / "backups",
        research_dir=operations.cfg.RESEARCH_DIR,
    )
    for phase in ("old", "new"):
        bundle = migrator.create_backup_bundle(**kwargs)["bundle_dir"]
        migrator.verify_backup_bundle(bundle)
        restored = tmp_path / phase / "system.db"
        migrator.restore_backup_bundle(bundle, restored)
        assert migrator.run_migrations(restored) == (
            ["0007_user_access.sql", "0008_update_mode.sql"] if phase == "old" else []
        )
        assert migrator.run_migrations(restored) == []
        with closing(sqlite3.connect(restored)) as conn:
            rows = conn.execute(
                "SELECT id,username,role,is_active,password_hash,salt,last_login_at,must_change_password,version FROM users ORDER BY id"
            ).fetchall()
            assert rows == [
                (9, "before", "admin", 1, "hash", "salt", None, 0, 1),
                (10, "paused", "viewer", 0, "other", "s", None, 0, 1),
            ]
            assert conn.execute("SELECT user_id FROM forecast_runs").fetchall() == [(10,)]
            assert conn.execute("SELECT uploaded_by FROM datasets").fetchall() == [(10,)]
        if phase == "old":
            assert migrator.run_migrations(db) == ["0007_user_access.sql", "0008_update_mode.sql"]


def test_account_backup_requires_login_schema(source):
    with closing(sqlite3.connect(source["db_path"])) as conn, conn:
        conn.execute("ALTER TABLE users RENAME COLUMN last_login_at TO broken_login_at")
    with pytest.raises(ValueError, match="账号管理"):
        migrator.create_backup_bundle(**source)


@pytest.mark.parametrize("enabled,mode", [(0, "offline"), (1, "online")])
def test_upgrade_0007_preserves_schedule_and_restores_update_mode(
    tmp_path, monkeypatch, enabled, mode
):
    old_scripts = tmp_path / "migrations"
    old_scripts.mkdir()
    db = tmp_path / "prior.db"
    for sql in migrator.MIGRATIONS_DIR.glob("000[1-7]_*.sql"):
        shutil.copyfile(sql, old_scripts / sql.name)
    with monkeypatch.context() as old:
        old.setattr(migrator, "MIGRATIONS_DIR", old_scripts)
        assert len(migrator.run_migrations(db)) == 7
    schedule = (enabled, 96, 1800000000.5, 17)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "UPDATE ev_config SET enabled=?,hours=?,next_run=?,schedule_version=? WHERE id=1",
            schedule,
        )
    source = dict(
        db_path=db,
        upload_dir=tmp_path / "uploads",
        updates_dir=tmp_path / "updates",
        backup_root=tmp_path / "backups",
        research_dir=operations.cfg.RESEARCH_DIR,
    )
    # 在独立目录恢复升级前备份，升级副本时不会修改原库或备份。
    old_bundle = migrator.create_backup_bundle(**source)["bundle_dir"]
    upgraded = tmp_path / "upgraded" / "system.db"
    migrator.restore_backup_bundle(old_bundle, upgraded)
    assert migrator.run_migrations(upgraded) == ["0008_update_mode.sql"]
    assert migrator.run_migrations(upgraded) == []
    assert migrator.get_migration_status(db)["current_version"] == "0007"
    query = "SELECT enabled,hours,next_run,schedule_version,update_mode FROM ev_config WHERE id=1"
    with closing(sqlite3.connect(upgraded)) as conn, conn:
        assert conn.execute(query).fetchone() == (*schedule, "auto")
        for invalid in (None, "invalid", "OFFLINE"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute("UPDATE ev_config SET update_mode=? WHERE id=1", (invalid,))
        conn.execute("UPDATE ev_config SET update_mode=? WHERE id=1", (mode,))

    source["db_path"] = upgraded
    bundle = migrator.create_backup_bundle(**source)["bundle_dir"]
    restored = tmp_path / "restored" / "system.db"
    migrator.restore_backup_bundle(bundle, restored)
    assert migrator.run_migrations(restored) == []
    with closing(sqlite3.connect(restored)) as conn:
        assert conn.execute(query).fetchone() == (*schedule, mode)


@pytest.mark.parametrize(
    "sql",
    [
        "ALTER TABLE ev_config RENAME COLUMN update_mode TO broken_mode",
        "DELETE FROM ev_config WHERE id=1",
    ],
)
def test_backup_rejects_incomplete_update_mode_schema(source, sql):
    with closing(sqlite3.connect(source["db_path"])) as conn, conn:
        conn.execute(sql)
    with pytest.raises(ValueError, match="更新计划"):
        migrator.create_backup_bundle(**source)
