"""管理员可复核已存快照，校验失败或未发布均不改写发布记录。"""

import json

from backend.core.database import db_conn
from backend.repositories import snapshot_repository as snapshots
from backend.verification.audit import BUNDLE, load_json, verify_snapshot


def test_admin_replay_is_read_only(client, register_login):
    _, admin = register_login(admin=True)
    _, viewer = register_login()
    with db_conn() as conn:
        idx = conn.execute(
            "SELECT id FROM ev_snapshots WHERE month='2026-10' AND state='已入库'"
        ).fetchone()[0]
        before = snapshots.snapshot_record(conn, idx)
        assert before is not None
    url = f"/api/update-center/snapshots/{idx}/verify"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=viewer).status_code == 403
    assert client.get(url.replace(str(idx), "999999"), headers=admin).status_code == 404
    result = client.get(url, headers=admin).json()
    assert result["status"] == "verified" and result["evidence"] == "row_hashes"
    assert result["sales"] == 1647263 and result["row_count"] == 629
    with db_conn() as conn:
        assert snapshots.snapshot_record(conn, idx) == before
        snap = json.loads(before[-1])
        snap["pages"][0]["sha256"] = ""
        conn.execute("UPDATE ev_snapshots SET body=? WHERE id=?", (json.dumps(snap), idx))
    failed = client.get(url, headers=admin).json()
    assert failed["status"] == "failed" and failed["sales"] is None
    with db_conn() as conn:
        stored = snapshots.snapshot_record(conn, idx)
        assert stored is not None and stored["state"] == "已入库"


def test_explicit_empty_evidence_cannot_turn_into_zero():
    from backend.collection.oweidata import CAPTURE_FORMAT, COLUMNS, EMPTY_NOTICE

    snap = load_json(BUNDLE / "2026-11.json")
    snap.update(
        capture_format=CAPTURE_FORMAT,
        columns=COLUMNS,
        empty_notice={"year": "2026", "month": "11月", "text": EMPTY_NOTICE},
    )
    empty = verify_snapshot(snap, "2026-11")
    assert empty["status"] == "unpublished" and empty["sales"] is None
    snap["empty_notice"]["month"] = "10月"
    assert verify_snapshot(snap, "2026-11")["status"] == "failed"
