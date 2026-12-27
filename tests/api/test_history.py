from backend.core import config
from backend.services import market_service as market


def test_history_access_and_no_path_injection(client, register_login):
    from backend.api.routers.history_update import ROUTE

    _, admin = register_login(admin=True)
    _, other = register_login()
    for p in ("", "/clean", "/file/-1", "/file/0"):
        assert client.get(ROUTE + p, headers=other).status_code == 403
    for kind in ("full", "transfer"):
        assert client.post("/api/update-center/run/" + kind, headers=other).status_code == 403
    for idx in ("-2", "190"):
        assert client.get(ROUTE + "/file/" + idx, headers=admin).status_code == 404
    overview = client.get(ROUTE, headers=admin).json()
    assert overview["baseline"]["rows"] == len(market.SPECS)
    assert client.get(ROUTE + "/clean", headers=admin).content == config.SPECS_FILE.read_bytes()


def test_full_reconciliation():
    import json

    from backend.collection.full_catalog import read
    from backend.domain.teacher_schema import BASE_DIR, HEAD
    from backend.verification.history_audit import decision, state

    d = json.loads((BASE_DIR / "facts.json").read_text(encoding="utf-8"))
    rows = read(BASE_DIR / "checks.json.gz")
    columns = read(BASE_DIR / "columns.json.gz")
    assert d["teacher"] == sum(d["coverage"].values()) == len(rows) == 10653
    assert d["touched"] == d["series"] >= 7225 and d["brand_visits"] == d["brands"]
    assert len(columns) == len(HEAD) == 1689
    assert all(sum(x[2:8]) == 10653 for x in columns)
    assert sum(d["all_ids"].values()) == d["directory_ids"]
    assert all(sum(x[8:14]) == 1689 for x in rows)
    assert (
        state(11, "-", "") == "B" and state(11, "0", "0") == "E" and state(11, "220", "331") == "D"
    )
    assert state(15, "4750×1921×1624", "4750*1921*1624") == "E"
    assert decision({"x": None, "y": None}) == ("多编号", None)
    assert d["clean"]["rows"] + d["clean"]["removed"] == 10653
    assert sum(d["clean"]["status"].values()) == 10653


def test_verified_master_cells_and_uniqueness():
    import csv

    from backend.domain.param_data import HEAD, key, read_clean
    from backend.domain.teacher_schema import BASE_DIR, EMPTY

    original = read_clean()
    assert next(original) == HEAD
    names = set()
    example = {}
    for row in original:
        assert len(row) == 1689
        assert row[0] not in EMPTY
        assert row[2] == ""
        assert key(row[0]) not in names
        names.add(key(row[0]))
        if row[0].startswith("Model Y 2024款"):
            example[row[0]] = (row[11], row[16])
    assert (market.SPECS.energy_type == "未注明").sum() == 11
    assert len(names) == len(market.SPECS) == 9851
    assert set(example.values()) == {("220", "5.9"), ("331", "5"), ("357", "3.7")}
    with (BASE_DIR / "清洗去向.csv").open(encoding="utf-8-sig", newline="") as f:
        records = list(csv.DictReader(f))
    ids = [r["配置编号"] for r in records if r["处理"] == "纳入主表"]
    assert len(records) == 10653 and len(ids) == len(names) == len(set(ids))


def test_full_task_stop_keeps_previous_report(tmp_path, monkeypatch):
    from backend.services import history_service as full

    monkeypatch.setattr(full, "STORE", tmp_path)
    full.sc.STOP_SWEEP.set()
    try:
        assert full.run_full("test", lambda s: None)[0] == "已停止"
        assert full.current() == full.BASE_DIR
    finally:
        full.sc.STOP_SWEEP.clear()


def test_real_measurements_and_no_restore():
    import csv

    from backend.collection.full_catalog import read
    from backend.domain.param_data import read_clean
    from backend.domain.teacher_schema import BASE_DIR, ROOT

    assert all(not x[6] for x in read(BASE_DIR / "checks.json.gz"))
    assert not (ROOT / "02_汽车之家参数核验.html").exists()
    with (BASE_DIR / "修正明细.csv").open(encoding="utf-8-sig") as fp:
        assert all("原值" not in x for x in next(csv.reader(fp)))
    r = next(r for r in read_clean() if r[0] == "Modern in 2023款 610km 尊享版")
    assert r[15] == "" and r[23] == "1538"


def test_config_cache_and_secondary_id(tmp_path):
    import gzip
    import hashlib

    from backend.collection.year_capture import alternatives, digest, pending_page, save, url

    page = tmp_path / "spec_123.html.gz"

    def cache(**kw):
        d = dict(url=url("spec", "123"), **kw)
        d["sha256"] = digest(d)
        save(tmp_path, "spec_123", d)
        return pending_page(tmp_path, "spec", "123")

    assert cache(http=200, error="配置表不可读")
    rows = [("1", i, "A 2020款 B", "", "停售", "") for i in ("123", "124")]
    assert alternatives(rows, [("spec", "123")], tmp_path) == [("spec", "124")]
    assert cache(http=None, error="TimeoutError")
    assert not cache(http=429, error="HTTP 429")
    assert not cache(http=200, error="需验证")
    stamp = hashlib.sha256(b"page").hexdigest()
    assert cache(http=200, ids=["123"], html_sha256=stamp)
    page.write_bytes(gzip.compress(b"page"))
    assert not cache(http=200, ids=["123"], html_sha256=stamp)
    page.write_bytes(b"bad")
    assert cache(http=200, ids=["123"], html_sha256=stamp)


def test_transient_retry_and_no_retry_for_access_control(monkeypatch):
    import time

    from backend.collection import oweidata as ow

    monkeypatch.setattr(time, "sleep", lambda s: None)
    seq = []

    def run(month, cb):
        err = seq.pop(0)
        out = dict(step="打开网页", pages=[], requests=[], error=err, complete=not err)
        cb(out)
        return out

    monkeypatch.setattr(ow, "_collect_once", run)
    seq.extend(["TimeoutError", None])
    snap = ow.collect("2026-05")
    assert "retries" in snap and isinstance(snap["retries"], list)
    assert snap["complete"] and len(snap["retries"]) == 1 and not seq
    for err in ("HTTP 403", "HTTP 429", "页面需要登录", "需要安全验证", "表头变化"):
        seq.append(err)
        assert ow.collect("2026-05")["error"] == err and not seq
    seq.extend(["TimeoutError"] * 3)
    assert ow.collect("2026-05")["error"] and len(seq) == 1


def test_report_quality_gate():
    import copy
    import json

    from backend.services.history_service import BASE_DIR, quality_gate

    before = json.loads((BASE_DIR / "facts.json").read_text(encoding="utf8"))
    assert not quality_gate(before, before["clean"], before)
    obj = copy.deepcopy(before)
    obj["stats"]["参数页异常"] = obj["stats"]["参数页"]
    obj["configs"] = 1
    obj["clean"]["metrics"]["cells"] = 1
    assert len(quality_gate(obj, obj["clean"], before)) >= 3
