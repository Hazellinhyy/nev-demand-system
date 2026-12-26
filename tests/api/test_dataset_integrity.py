"""文件和 SQLite 边界。用真实账号、临时归档和故障注入核对审核结果。"""

import pytest
from fastapi import HTTPException

from backend.core import config
from backend.core.database import db_conn
from backend.services import dataset_service as datasets

DATA = "/api/datasets"
CSV = "车型,月份,销量\nA,2025-01,1\n".encode()


@pytest.fixture
def archive(client, register_login):
    user, headers = register_login(admin=True)

    def save(content=CSV, name="sales.csv"):
        return client.post(DATA + "/upload", headers=headers, files={"file": (name, content)})

    response = save()
    assert response.status_code == 200
    did = response.json()["id"]
    return user, headers, did, next(config.UPLOAD_DIR.glob("*.csv")), save


def review(client, headers, did, **body):
    return client.patch(f"/api/admin/datasets/{did}/review", headers=headers, json=body)


def test_same_size_replacement_is_not_scored_or_approved(archive, client):
    _, headers, did, path, _ = archive
    path.write_bytes(CSV.replace(b",1\n", b",9\n"))
    row = client.get(f"{DATA}/{did}", headers=headers).json()
    assert row["quality_report"]["sample_rows_checked"] == 0
    assert not row["verified"] and "不符" in row["quality_report"]["switch_approval_status"]
    denied = review(client, headers, did, decision="approve")
    assert denied.status_code == 409
    path.unlink()
    assert review(client, headers, did, decision="approve").status_code == 409
    with db_conn() as conn:
        assert conn.execute("SELECT status FROM datasets").fetchone()[0] == "待审核"
        assert (
            conn.execute(
                "SELECT count(*) FROM audit_logs WHERE action='dataset.review'"
            ).fetchone()[0]
            == 0
        )
    assert review(client, headers, did, decision="reject").status_code == 200


def test_upload_rollback_removes_only_uncommitted_file(archive, monkeypatch):
    _, _, _, path, save = archive

    def fail(**kw):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(datasets, "record_audit_log", fail)
    assert save().status_code == 500
    with db_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM datasets").fetchone()[0] == 1
    assert list(path.parent.iterdir()) == [path] and path.read_bytes() == CSV


def test_old_review_and_delete_cannot_override_new_decision(archive, client):
    _, headers, did, path, _ = archive
    approved = review(client, headers, did, decision="approve", expected_reviewed_at=None)
    assert approved.status_code == 200
    rejected = review(client, headers, did, decision="reject", expected_reviewed_at=None)
    assert rejected.status_code == 409
    assert client.delete(f"{DATA}/{did}?expected_reviewed_at=", headers=headers).status_code == 409
    assert path.is_file()
    after = client.get(f"{DATA}/{did}", headers=headers).json()
    assert after["status"] == "已审核通过" and after["verified"]
    assert (
        review(
            client, headers, did, decision="reject", expected_reviewed_at=after["reviewed_at"]
        ).status_code
        == 200
    )


def test_role_checked_at_each_archive_write(archive):
    user, _, did, path, _ = archive
    with db_conn() as conn:
        conn.execute("UPDATE users SET role='viewer' WHERE id=?", (user["id"],))
    for op in [
        lambda: datasets.review_dataset_item(did, {"decision": "approve"}, user),
        lambda: datasets.delete_dataset_item(did, user),
    ]:
        with pytest.raises(HTTPException) as denied:
            op()
        assert denied.value.status_code == 403
    assert path.read_bytes() == CSV


def test_large_dataset_reports_total_separately_from_checked_rows(archive, client):
    _, headers, _, _, save = archive
    response = save(b"month,sales\n" + b"2025-01,2\n" * 100001)
    assert response.json()["rows"] == 100001
    detail = client.get(f"{DATA}/{response.json()['id']}", headers=headers).json()
    assert detail["row_count"] == 100001
    assert detail["quality_report"]["sample_rows_checked"] == 100000


def test_delete_failure_does_not_commit_audit_or_remove_record(archive, monkeypatch, client):
    _, headers, did, path, _ = archive

    def fail(**kw):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(datasets, "record_audit_log", fail)
    assert client.delete(f"{DATA}/{did}", headers=headers).status_code == 500
    assert path.read_bytes() == CSV
    assert client.get(f"{DATA}/{did}", headers=headers).status_code == 200


@pytest.mark.parametrize("case_variant", [False, True], ids=["same-name", "case-variant"])
def test_delete_keeps_shared_attachment_until_last_reference(archive, client, case_variant):
    _, headers, did, path, save = archive
    other = save(name="second.csv").json()["id"]
    alias = path.with_name(path.name.upper()) if case_variant else path
    # 尊重上传目录所在卷的大小写规则，大小写敏感时两个文件的内容也可能相同。
    shared = alias.exists() and alias.samefile(path)
    if not shared:
        alias.write_bytes(CSV)
    with db_conn() as conn:
        old = conn.execute("SELECT stored_name FROM datasets WHERE id=?", (other,)).fetchone()[0]
        (path.parent / old).unlink()
        conn.execute("UPDATE datasets SET stored_name=? WHERE id=?", (alias.name, other))

    assert client.delete(f"{DATA}/{did}", headers=headers).json() == {
        "deleted": did,
        "cleanup_pending": False,
    }
    assert alias.read_bytes() == CSV and path.exists() == shared
    assert client.get(f"{DATA}/{other}", headers=headers).json()["verified"]
    with db_conn() as conn:
        row = conn.execute(
            "SELECT result,detail FROM audit_logs WHERE action='dataset.delete' AND target_id=?",
            (str(did),),
        ).fetchone()
        assert row["result"] == "deleted"
        assert ("保留共用附件" in row["detail"]) == shared

    assert client.delete(f"{DATA}/{other}", headers=headers).json() == {
        "deleted": other,
        "cleanup_pending": False,
    }
    assert not list(path.parent.iterdir())


def test_file_path_must_not_reference_a_different_directory(archive, client):
    _, headers, did, path, _ = archive
    other = path.parent.parent / "outside.csv"
    other.write_bytes(CSV)
    with db_conn() as conn:
        conn.execute("UPDATE datasets SET stored_name=? WHERE id=?", ("../outside.csv", did))
    assert client.delete(f"{DATA}/{did}", headers=headers).status_code == 409
    assert other.read_bytes() == CSV and path.is_file()


def test_unreadable_archive_with_matching_registration_cannot_pass_review(archive, client):
    _, headers, did, _, _ = archive
    # 旧档案的登记格式与实际内容不一致，即使字节数和摘要都匹配也不能批准。
    with db_conn() as conn:
        conn.execute("UPDATE datasets SET file_type='.xlsx' WHERE id=?", (did,))
    detail = client.get(f"{DATA}/{did}", headers=headers)
    assert detail.status_code == 200 and not detail.json()["verified"]
    assert review(client, headers, did, decision="approve").status_code == 409
    assert review(client, headers, did, decision="reject").status_code == 200


def test_failed_cleanup_after_commit_is_reported(archive, client, monkeypatch):
    _, headers, did, path, _ = archive
    unlink = type(path).unlink

    def busy(self, *args, **kwargs):
        if self.name.endswith(".pending-delete"):
            raise PermissionError("busy")
        return unlink(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(type(path), "unlink", busy)
        result = client.delete(f"{DATA}/{did}", headers=headers)
    assert result.json() == {"deleted": did, "cleanup_pending": True}
    assert not path.exists()
    assert next(path.parent.glob("*.pending-delete")).read_bytes() == CSV
    assert client.get(f"{DATA}/{did}", headers=headers).status_code == 404
