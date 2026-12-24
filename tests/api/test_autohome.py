import pytest

from backend.services import update_worker as update_center
from backend.core.database import db_conn

AH = "/api/update-center/autohome"


def test_actual_autohome_capture_and_original_csv():
    from collections import Counter

    from backend.domain import param_data as params

    assert not hasattr(params, "audit_hash")
    assert not (params.BASE / "evidence/full/pairs.jsonl.gz").exists()
    assert (
        len(params.HEAD) == 1689 and sum(map(len, params.originals().values())) == 9851
    )
    pages = params.load_fixture("current")
    records = [r for pg in pages for r in params.project(pg)]
    assert (
        len(pages) == 159
        and len(records) == len({r["spec_id"] for r in records}) == 1445
    )
    assert Counter(params.classify(r)[0] for r in records) == {
        "新增候选": 1358,
        "主表同款": 61,
        "身份冲突": 26,
    }
    matches = [
        params.compare_row(r) for r in records if params.classify(r)[0] == "主表同款"
    ]
    assert sum(x["keys_equal"] == 7 for x in matches) == 61
    assert sum(x["diff"] == 0 for x in matches) == 41
    pages[0]["values"][0][1] = "数据被改动"
    with pytest.raises(ValueError):
        list(params.project(pages[0]))


def test_autohome_history_and_price_semantics():
    from backend.domain import param_data as p
    from backend.services import spec_service as sc

    hist = p.load_fixture("historical")[0]
    records = list(p.project(hist))
    checks = [p.compare_row(r) for r in records]
    assert [r["line"] for r in checks] == [5299, 5300, 5301]
    assert all(r["keys_equal"] == 7 for r in checks)
    assert [r["fields"]["最大功率(kW)"] for r in records] == ["220", "331", "357"]
    assert all(
        "经销商报价" not in r["fields"] and "二手价" in r["extra"]["参考价(元)"]
        for r in records
    )
    with pytest.raises(ValueError):
        sc.shape(hist)


def test_autohome_permissions_and_input(client, register_login):
    _, admin = register_login()
    _, viewer = register_login()
    for path in ["/search", "/pages/1", "/export"]:
        assert client.get(AH + path, headers=viewer).status_code == 403
    for method in ["specs", "both", "catalog", "sweep"]:
        assert (
            client.post("/api/update-center/run/" + method, headers=viewer).status_code
            == 403
        )
    assert client.patch(AH + "/review", json={}, headers=viewer).status_code in (
        404,
        405,
    )
    assert (
        client.post("/api/update-center/stop-sweep", headers=viewer).status_code == 403
    )
    for query in ["?sid=0", "?sid=foo", "?sid=http://example.com", "?limit=51"]:
        assert (
            client.post(
                "/api/update-center/run/specs" + query, headers=admin
            ).status_code
            == 400
        )
    assert (
        client.get(AH + "/search?q=5769", headers=admin).json()[0]["name"] == "Model Y"
    )


def test_auto_export_same_header(client, register_login):
    import csv
    import io

    from backend.domain.param_data import HEAD, read_clean

    _, admin = register_login()
    d = client.get("/api/update-center/summary", headers=admin).json()["parameters"]
    assert (d["checked"], d["rows"], d["active"], d["issues"]) == (
        1462,
        13284,
        13213,
        71,
    )
    assert not any(r["status"] == "待审核" for r in d["items"])
    y = next(x for x in d["items"] if x["sid"] == "5769")
    assert y["status"] == "已入库"
    assert (
        len(client.get(AH + "/pages/" + str(y["id"]), headers=admin).json()["items"])
        == 4
    )
    merged = client.get(AH + "/export", headers=admin).content
    rows = csv.reader(io.StringIO(merged.decode("gb18030"), newline=""))
    for expected in read_clean():
        assert next(rows) == expected
    names = set()
    for row in rows:
        assert len(row) == len(HEAD) == 1689
        assert row[0] not in names
        names.add(row[0])
    assert len(names) == 13213
    assert (
        client.get("/api/health", headers={"X-NEV-Version": "extended"}).json()[
            "spec_rows"
        ]
        == 23064
    )


def test_active_has_only_eligible_records():
    from backend.services import spec_service as sc

    with db_conn() as c:
        assert all(sc.classify(x)[0] == "新增候选" for x in sc.active(c))
        assert c.execute("SELECT count(*) FROM ah_active").fetchone()[0] == 13213
        assert (
            c.execute("SELECT count(*) FROM ah_pages WHERE status='待审核'").fetchone()[
                0
            ]
            == 0
        )


def test_combined_fetch_succeeds_when_ranking_empty(monkeypatch):
    from backend.services import spec_service as sc
    from backend.verification.audit import BUNDLE, load_json

    calls = []

    def mock_run(*args, task_id):
        assert task_id == idx
        calls.append(args[2:])
        return "无变化", "汽车之家已读 4 个配置"

    monkeypatch.setattr(sc, "run", mock_run)
    monkeypatch.setattr(
        update_center, "collect", lambda *args: load_json(BUNDLE / "2026-11.json")
    )
    with db_conn() as c:
        idx = c.execute("INSERT INTO ev_runs(state) VALUES('运行中')").lastrowid
    assert update_center.LOCK.acquire(False)
    update_center.execute(idx, "both", "测试")
    with db_conn() as c:
        job = c.execute("SELECT * FROM ev_runs WHERE id=?", (idx,)).fetchone()
    assert calls == [(None, 8, False)] and job["state"] == "已完成"
    assert "暂无数据" in job["message"] and "汽车之家已读" in job["message"]


def test_specs_unavailable_does_not_delete_old_page(monkeypatch):
    from contextlib import nullcontext

    from backend.services import spec_service as sc

    def failed(page, sid):
        raise ValueError("HTTP 503")

    monkeypatch.setattr(sc.ah, "session", lambda: nullcontext(None))
    monkeypatch.setattr(sc.ah, "fetch", failed)
    status, msg = sc.run("测试", lambda s: None, "5769")
    assert status == "失败" and "503" in msg
    with db_conn() as c:
        assert sc.summary(c)["rows"] == 13284
        import json

        pg = json.loads(
            c.execute(
                "SELECT body FROM ah_pages WHERE sid='5769' ORDER BY id DESC LIMIT 1"
            ).fetchone()[0]
        )
        assert sc.stage(c, sc.shape(pg), "重试") == 0
        assert sc.summary(c)["rows"] == 13284
        assert (
            c.execute("SELECT problem FROM ah_catalog WHERE sid='5769'").fetchone()[0]
            is None
        )


def test_rotation_skip_and_stop(monkeypatch):
    from contextlib import nullcontext
    from datetime import datetime, timedelta

    from backend.services import spec_service as sc

    with db_conn() as c:
        first = sc.plan(c, 8, None)
        assert len(first) == 8 and "5769" not in first
        c.execute("UPDATE ah_catalog SET checked=? WHERE sid=?", (sc.now(), first[0]))
        assert sc.plan(c, 8, None)[0] == first[1]
        assert first[0] not in sc.plan(
            c, None, None, datetime.now(sc.CST) - timedelta(days=1)
        )
        c.execute("UPDATE ah_meta SET synced=?", (sc.now(),))
    monkeypatch.setattr(sc.ah, "session", lambda: nullcontext(None))
    sc.STOP_SWEEP.set()
    try:
        assert sc.run("检查", lambda s: None, limit=None)[0] == "已停止"
    finally:
        sc.STOP_SWEEP.clear()
