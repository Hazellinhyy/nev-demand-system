"""采集接口的权限、下载兼容性与忙锁保护。只使用随包快照。"""

import csv
import io
import threading

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.api.dependencies import current_user
from backend.domain.param_data import HEAD
from backend.services import update_worker as update_center

pytestmark = pytest.mark.usefixtures("isolated_local_db")

ROOT = "/api/update-center"
AH = ROOT + "/autohome"
PROTECTED = [
    ("GET", "/summary"),
    ("GET", "/compare.csv"),
    ("GET", "/snapshots/1"),
    ("GET", "/snapshots/1/verify"),
    ("POST", "/offline-packages"),
    ("POST", "/run/offline"),
    ("POST", "/run/specs"),
    ("POST", "/stop-sweep"),
    ("PATCH", "/schedule"),
    ("GET", "/history.csv"),
    ("GET", "/nev-history.csv"),
    ("GET", "/historical-groups.csv"),
    ("GET", "/high-sales.csv"),
    ("GET", "/six-models.csv"),
    ("GET", "/audited-sales.csv"),
    ("GET", "/autohome/search"),
    ("GET", "/autohome/summary"),
    ("GET", "/autohome/pages/1"),
    ("GET", "/autohome/export"),
]


@pytest.fixture
def admin_api():
    from backend.services.auth_service import initialize_admin

    client = TestClient(main.app)
    credentials = {"username": "test", "password": "TestPass123"}
    initialize_admin(**credentials)
    auth = client.post("/api/auth/login", json=credentials)
    assert auth.status_code == 200
    client.headers["Authorization"] = "Bearer " + auth.json()["token"]
    return client


def test_update_routes_require_admin(monkeypatch):
    api = TestClient(main.app)
    # 保持忙锁，即使鉴权回归也不会启动真实补采。
    with update_center.LOCK:
        for method, suffix in PROTECTED:
            for role, status in [(None, 401), ("viewer", 403), ("analyst", 403)]:
                with monkeypatch.context() as patch:
                    if role:
                        patch.setitem(
                            main.app.dependency_overrides,
                            current_user,
                            lambda role=role: {"id": 1, "username": "test", "role": role},
                        )
                    body = {"enabled": False, "hours": 24} if method == "PATCH" else None
                    res = api.request(method, ROOT + suffix, json=body)
                    assert res.status_code == status, (method, suffix, role, res.status_code)


def test_spec_page_alias_and_pagination(admin_api):
    page = admin_api.get(AH + "/summary?q=5769&page=0&size=101").json()
    assert (page["page"], page["size"]) == (1, 100)
    row = next(item for item in page["items"] if item["sid"] == "5769")
    assert (row["total"], row["exact"], row["changed"]) == (row["n"], row["matched"], row["issue"])
    url = AH + "/export?scope=page"
    response = admin_api.get(f"{url}&page_id={row['id']}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"] == 'attachment; filename="autohome_page.csv"'
    assert admin_api.get(f"{url}&idx={row['id']}&page_id={2**63 - 1}").content == response.content
    assert admin_api.get(f"{url}&page_id=-1").status_code == 422
    rows = csv.reader(io.StringIO(response.content.decode("gb18030"), newline=""))
    assert next(rows) == list(HEAD)
    assert len(list(rows)) == row["n"]
    assert admin_api.get(AH + "/pages/-1").status_code == 422
    assert admin_api.get(f"{AH}/pages/{2**63 - 1}").status_code == 404
    assert admin_api.get(AH + "/export?scope=invalid").status_code == 400


def test_snapshot_exports_and_busy_lock(admin_api):
    info = admin_api.get(ROOT + "/summary").json()
    item = next(i for i in info["items"] if i["month"] == "2026-05")
    url = f"{ROOT}/snapshots/{item['id']}"
    snapshot = admin_api.get(url + "?fmt=json").json()
    assert snapshot["month"] == "2026-05"
    assert len(snapshot["rows"]) == 609
    for path, filename in [
        (url, "2026-05.csv"),
        (ROOT + "/compare.csv", "may_by_rank.csv"),
        (ROOT + "/compare.csv?mode=model", "may_by_model.csv"),
        (ROOT + "/compare.csv?mode=release", "may_review.csv"),
        (ROOT + "/high-sales.csv", "high_sales.csv"),
        (ROOT + "/six-models.csv", "six_models.csv"),
        (ROOT + "/audited-sales.csv", "audited_sales.csv"),
        (ROOT + "/historical-groups.csv", "historical_groups.csv"),
        (ROOT + "/history.csv", "validated_history.csv"),
        (ROOT + "/nev-history.csv", "nev_history.csv"),
    ]:
        response = admin_api.get(path)
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/csv; charset=utf-8"
        assert response.headers["content-disposition"] == f'attachment; filename="{filename}"'
        assert response.content
    assert admin_api.get(ROOT + "/snapshots/-1").status_code == 422
    assert admin_api.get(f"{ROOT}/snapshots/{2**63 - 1}").status_code == 404
    with update_center.LOCK:
        assert admin_api.post(ROOT + "/run/specs?sid=5769").status_code == 409
        assert admin_api.get(ROOT + "/system-status").json()["busy"] is True
    assert admin_api.post(ROOT + "/stop-sweep").status_code == 409


def test_sweep_stop_retry_and_audit(admin_api, monkeypatch):
    from backend.core.database import db_conn
    from backend.repositories.task_repository import create_task_run, finish_task_run
    from backend.services import spec_service as spec_center

    with db_conn() as conn:
        task_id = create_task_run(conn, "sweep", "test", "2026-07-01T00:00:00", targets=["123"])
    url = f"{ROOT}/tasks/{task_id}"
    monkeypatch.setattr(spec_center, "STOP_SWEEP", threading.Event())
    starts = []

    dispatch = update_center.start

    def start(kind, actor, *, sid, limit, parent_task_id, user):
        assert parent_task_id == task_id
        assert (sid, limit) == (None, 8)
        starts.append((kind, actor))
        return dispatch(kind, actor, sid, limit, parent_task_id=parent_task_id, user=user)

    monkeypatch.setattr(update_center, "start", start)
    monkeypatch.setattr(spec_center, "run", lambda *a, **kw: ("无变化", "已检查"))
    monkeypatch.setattr(update_center, "reload_view", lambda: None)
    assert admin_api.post(url + "/retry").status_code == 409
    assert not starts
    assert admin_api.post(ROOT + "/stop-sweep").status_code == 200
    assert spec_center.STOP_SWEEP.is_set()
    with db_conn() as conn:
        finish_task_run(conn, task_id, "已停止", "保留已完成记录", "2026-07-01T00:01:00")
    assert admin_api.get(url).json()["supported_actions"] == ["resume", "retry"]
    assert admin_api.post(url + "/retry").json() == {
        "retried_from": task_id,
        "kind": "sweep",
        "id": task_id + 1,
    }
    wait_for_task()
    assert starts == [("sweep", "test")]
    with db_conn() as conn:
        actions = [
            row[0]
            for row in conn.execute(
                "SELECT action FROM audit_logs WHERE action LIKE 'update_center.%' ORDER BY id"
            )
        ]
    assert actions == ["update_center.stop_sweep", "update_center.retry.sweep"]


def test_busy_lock_does_not_consume_schedule(monkeypatch):
    from backend.core.database import db_conn
    from backend.repositories.task_repository import get_scheduler_config, update_scheduler_config
    from backend.services.scheduler_service import run_scheduler_tick

    starts = []
    start = update_center.start

    def tracked_start(*args, **kwargs):
        starts.append(args)
        return start(*args, **kwargs)

    monkeypatch.setattr(update_center, "start", tracked_start)
    monkeypatch.setattr(update_center, "sales_job", lambda *args: ("无变化", "未更新"))
    monkeypatch.setattr(update_center.sc, "run", lambda *a, **kw: ("无变化", "已检查"))
    monkeypatch.setattr(update_center, "reload_view", lambda: None)
    with db_conn() as conn:
        update_scheduler_config(conn, True, 24, 0)
    with update_center.LOCK:
        run_scheduler_tick()
        assert not starts
        with db_conn() as conn:
            assert get_scheduler_config(conn)["next_run"] == 0
    run_scheduler_tick()
    wait_for_task()
    run_scheduler_tick()
    assert starts == [("both", "定时任务")]


def wait_for_task():
    # 等待真实后台线程提交结束状态并释放锁，不靠 sleep 推测完成时间。
    assert update_center.LOCK.acquire(timeout=10)
    update_center.LOCK.release()


@pytest.mark.parametrize(
    "kind,sid,limit", [("specs", "123", 3), ("specs", None, 15), ("both", None, 24)]
)
def test_retry_replays_exact_parameters(admin_api, monkeypatch, kind, sid, limit):
    from backend.services import spec_service as spec_center

    calls = []

    def fail(actor, progress, sid, limit, catalog_only, *, task_id):
        calls.append((sid, limit, task_id))
        return "失败", "离线模拟"

    monkeypatch.setattr(spec_center, "run", fail)
    monkeypatch.setattr(update_center, "sales_job", lambda *args: ("无变化", "未更新"))
    monkeypatch.setattr(update_center, "reload_view", lambda: None)

    query = {"limit": limit}
    if sid:
        query["sid"] = sid
    original = admin_api.post(f"{ROOT}/run/{kind}", params=query).json()["id"]
    wait_for_task()
    retry = admin_api.post(f"{ROOT}/tasks/{original}/retry").json()
    wait_for_task()
    assert retry["retried_from"] == original
    assert retry["id"] != original
    assert admin_api.get(f"{ROOT}/tasks/{original}").json()["retry_count"] == 1
    assert calls == [(sid, limit, original), (sid, limit, retry["id"])]
    for idx in [original, retry["id"]]:
        task = admin_api.get(f"{ROOT}/tasks/{idx}").json()["task"]
        assert task["params"] == {"sid": sid, "limit": limit, "kind": kind}
        assert task["state"] in ("失败", "部分失败") and task["can_retry"]
        assert task["trigger_source"] == ("manual" if idx == original else "retry")
        assert task["parent_task_id"] == (None if idx == original else original)
        assert len(task["targets"]) == (1 if sid else limit)


@pytest.mark.parametrize("raw", [None, "{}", '{"kind":"both","sid":null,"limit":2}', "broken"])
def test_legacy_or_invalid_parameters_never_start_a_guessed_task(admin_api, monkeypatch, raw):
    from backend.core.database import db_conn

    with db_conn() as conn:
        idx = conn.execute(
            "INSERT INTO ev_runs(kind,actor,state,params_json) VALUES('specs','test','中断',?)",
            (raw,),
        ).lastrowid
        conn.execute("INSERT INTO ev_snapshots(origin,body) VALUES('test','{}')")
    starts = []
    monkeypatch.setattr(update_center, "start", lambda *a, **kw: starts.append((a, kw)))
    url = f"{ROOT}/tasks/{idx}"
    detail = admin_api.get(url).json()
    if raw is None:
        assert detail["task"]["snapshot_link_status"] == "legacy_unknown"
    assert detail["task"]["params"] is None
    assert detail["supported_actions"] == []
    assert detail["related_snapshots"] == []
    assert admin_api.post(url + "/retry").status_code == 409
    assert not starts


def test_snapshot_history_follows_task_id_even_for_repeated_empty_months(admin_api, monkeypatch):
    from backend.core.database import db_conn
    from backend.repositories.task_repository import create_task_run
    from backend.verification.audit import BUNDLE, load_json

    empty = load_json(BUNDLE / "2026-11.json")
    with db_conn() as conn:
        ids = [create_task_run(conn, "next", "same", empty["started"]) for _ in range(2)]
    monkeypatch.setattr(update_center, "next_month", lambda conn: empty["month"])
    for idx in ids:

        def collect(month, callback):
            assert month == empty["month"]
            return {
                **empty,
                "retries": [{"task": idx}],
                "page_retries": [{"page": idx}],
            }

        monkeypatch.setattr(update_center, "collect", collect)
        assert update_center.sales_job(idx, "next", "same")[0] == "暂无数据"

    with db_conn() as conn:
        for i in range(12):
            update_center.add_snapshot(conn, {"month": f"2021-{i + 1:02d}"}, "same", task_id=ids[1])
    for idx, expected in zip(ids, [1, 13]):
        detail = admin_api.get(f"{ROOT}/tasks/{idx}").json()
        assert detail["task"]["snapshot_link_status"] == "recorded"
        assert len(detail["related_snapshots"]) == expected
        assert {r["task_id"] for r in detail["related_snapshots"]} == {idx}
        assert detail["retry_logs"] == [{"task": idx}, {"page": idx}]
        assert detail["retry_attempts_logged"] == 2
        snap = next(s for s in detail["related_snapshots"] if s["month"] == empty["month"])
        body = admin_api.get(f"{ROOT}/snapshots/{snap['id']}?fmt=json").json()
        assert body["retries"] == [{"task": idx}]


def test_spec_capture_links_only_new_pages(admin_api, monkeypatch):
    from contextlib import nullcontext

    from backend.domain.param_data import load_fixture
    from backend.services import spec_service as spec_center

    pg = load_fixture("current")[0]
    sid = pg["series_id"]
    monkeypatch.setattr(spec_center.ah, "session", lambda: nullcontext(None))
    monkeypatch.setattr(spec_center.ah, "fetch", lambda *args: pg)
    monkeypatch.setattr(spec_center.specs, "latest_page", lambda *args: None)
    monkeypatch.setattr(update_center, "reload_view", lambda: None)
    idx = admin_api.post(f"{ROOT}/run/specs?sid={sid}").json()["id"]
    wait_for_task()
    detail = admin_api.get(f"{ROOT}/tasks/{idx}").json()
    assert detail["related_snapshots"] == []
    (page,) = detail["related_spec_pages"]
    assert page["sid"] == sid and page["task_id"] == idx
    assert admin_api.get(f"{AH}/pages/{page['id']}").json()["task_id"] == idx


@pytest.mark.parametrize("kind", ["specs", "sweep"])
def test_retry_keeps_frozen_targets_and_skips_verified_pages(admin_api, monkeypatch, kind):
    from contextlib import nullcontext

    from backend.core.database import db_conn
    from backend.domain.param_data import load_fixture
    from backend.services import spec_service as sc

    pages = {page["series_id"]: page for page in load_fixture("current")}
    original = list(pages)[:3]
    first, second, third = original
    calls = []

    def fetch(page, sid):
        calls.append(sid)
        if len(calls) == 1 and kind == "sweep":
            sc.STOP_SWEEP.set()
        if kind == "specs" and sid == second and calls.count(second) == 1:
            raise ValueError("模拟第二个目标失败")
        return pages[sid]

    with db_conn() as conn:
        conn.execute("UPDATE ah_meta SET synced=?", (sc.now(),))
    monkeypatch.setattr(sc, "plan", lambda *args: original)
    monkeypatch.setattr(sc, "STOP_SWEEP", threading.Event())
    monkeypatch.setattr(sc.ah, "session", lambda: nullcontext(None))
    monkeypatch.setattr(sc.ah, "fetch", fetch)
    monkeypatch.setattr(update_center, "reload_view", lambda: None)
    query = "?limit=15" if kind == "specs" else ""
    idx = admin_api.post(f"{ROOT}/run/{kind}{query}").json()["id"]
    wait_for_task()
    url = f"{ROOT}/tasks/{idx}"
    parent = admin_api.get(url).json()["task"]
    assert parent["targets"] == original
    assert parent["completed"] == ([first] if kind == "sweep" else [first, third])
    assert parent["params"]["limit"] == (8 if kind == "sweep" else 15)
    assert parent["can_resume"] == (kind == "sweep")
    monkeypatch.setattr(sc, "plan", lambda *args: ["999"])
    retry = admin_api.post(url + "/retry").json()["id"]
    wait_for_task()
    child_url = f"{ROOT}/tasks/{retry}"
    child = admin_api.get(child_url).json()["task"]
    assert child["parent_task_id"] == idx and child["targets"] == original
    assert sorted(child["completed"]) == sorted(original)
    assert not child["can_resume"] and not child["can_retry"]
    assert admin_api.post(child_url + "/retry").status_code == 409
    assert admin_api.get(url).json()["task"] == parent
    assert calls == (original if kind == "sweep" else original + [second])


def test_snapshot_insert_and_link_rollback_together(admin_api):
    from backend.core.database import db_conn
    from backend.repositories.task_repository import create_task_run

    with db_conn() as conn:
        idx = create_task_run(conn, "next", "same", "2026-01-01")
    ref = None
    with pytest.raises(RuntimeError, match="中止事务"), db_conn() as conn:
        ref = update_center.add_snapshot(conn, {"month": "2020-01"}, "same", task_id=idx)
        raise RuntimeError("中止事务")
    assert ref is not None
    assert not admin_api.get(f"{ROOT}/tasks/{idx}").json()["related_snapshots"]
    assert admin_api.get(f"{ROOT}/snapshots/{ref}").status_code == 404


def test_conflicting_request_does_not_duplicate_dispatch(admin_api, monkeypatch):
    from backend.core.database import db_conn

    entered, finish = threading.Event(), threading.Event()
    received = []

    def capture(actor, progress, sid, limit, catalog_only, *, task_id):
        # 采集开始时，登记事务已结束，工作线程可以独立写库。
        with db_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            assert conn.execute("SELECT 1 FROM ev_runs WHERE id=?", (task_id,)).fetchone()
        received.append((sid, limit))
        entered.set()
        assert finish.wait(10)
        return "无变化", "离线检查"

    monkeypatch.setattr(update_center.sc, "run", capture)
    monkeypatch.setattr(update_center, "reload_view", lambda: None)
    try:
        idx = admin_api.post(ROOT + "/run/specs?sid=123").json()["id"]
        assert entered.wait(10)
        assert admin_api.post(ROOT + "/run/specs?sid=123").status_code == 409
        assert admin_api.post(f"{ROOT}/tasks/{idx}/retry").status_code == 409
        assert not admin_api.get(f"{ROOT}/tasks/{idx}").json()["supported_actions"]
    finally:
        finish.set()
        wait_for_task()
    assert received == [("123", 8)]
    assert admin_api.post(f"{ROOT}/tasks/{idx}/retry").status_code == 409


def test_full_checkpoint_is_bound_to_original_work_directory(admin_api, monkeypatch, tmp_path):
    from backend.services import history_service

    monkeypatch.setattr(history_service, "STORE", tmp_path)
    monkeypatch.setattr(update_center, "reload_view", lambda: None)
    monkeypatch.setattr(history_service.ah, "session", lambda: pytest.fail("不应访问外网"))
    monkeypatch.setattr(update_center.sc, "STOP_SWEEP", threading.Event())
    run = history_service.run_full
    workspaces = []

    def pause(*args, **kwargs):
        workspaces.append(kwargs["context"]["workspace"])
        update_center.sc.STOP_SWEEP.set()
        return run(*args, **kwargs)

    monkeypatch.setattr(history_service, "run_full", pause)
    first = admin_api.post(ROOT + "/run/full").json()["id"]
    wait_for_task()
    assert admin_api.get(ROOT + "/history").json()["resume_task_id"] == first
    marker = tmp_path / "work" / str(first) / "catalogue.json"
    marker.write_text("[]")
    second = admin_api.post(f"{ROOT}/tasks/{first}/retry").json()["id"]
    wait_for_task()
    assert admin_api.get(ROOT + "/history").json()["resume_task_id"] == second
    third = admin_api.post(ROOT + "/run/full").json()["id"]
    wait_for_task()
    assert workspaces == [first, first, third]
    assert marker.read_text() == "[]"
    assert not (tmp_path / "work" / str(third) / "catalogue.json").exists()


def test_invalid_research_address_not_recorded(admin_api):
    from backend.core.database import db_conn

    response = admin_api.post(
        "/api/research/collect",
        json={
            "domain": "battery",
            "month": "2026-05",
            "url": "https://www.ne-time.cn/web/article/40018?token=private",
        },
    )
    assert response.status_code == 409
    with db_conn() as conn:
        assert not conn.execute("SELECT * FROM research_sources").fetchall()
