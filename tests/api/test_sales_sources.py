import pytest

from backend.core.database import db_conn
from backend.services import update_worker as update_center


def test_source_integrity():
    from backend.verification.audit import BUNDLE, check_source, load_json

    for month in ["2026-10", "2026-05"]:
        data = load_json(BUNDLE / (month + ".json"))
        check_source(data, month)
        data["rows"][0][3] += 1
        with pytest.raises(ValueError):
            check_source(data, month)
    from backend.collection.oweidata import parse_row

    with pytest.raises(ValueError):
        parse_row(["1", "星愿", "1", "吉利汽车", "0.00", "2026年6月"], "2026-05")


def test_all_live_files_and_extension(client, register_login):
    import csv
    import io

    from backend.verification.audit import BUNDLE, check_source, load_json

    _, admin = register_login(admin=True)
    status = client.get("/api/update-center/summary", headers=admin).json()
    for month in ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10"]:
        check_source(load_json(BUNDLE / (month + ".json")), month)
        item = next(x for x in status["items"] if x["month"] == month)
        assert item["state"] == "已入库" and item["reviewer"] == "系统自动校验"
    v = client.get("/api/versions").json()
    assert (
        v["baseline"] == "2026-05" and v["extended"] == "2026-10" and v["approved_specs"] == 13213
    )
    data = client.get("/api/update-center/history.csv", headers=admin)
    rows = list(csv.reader(io.StringIO(data.content.decode("utf-8-sig"))))
    assert len(rows) == 1 + 68641 + 3076 and rows[-1][:4] == [
        "2026-10",
        "629",
        "羿驰01",
        "1",
    ]
    assert (
        client.get("/api/overview", headers={"X-NEV-Version": "extended"}).json()["latest_sales"]
        == 1647263
    )
    assert client.get("/api/overview").json()["latest_sales"] == 1522225


def test_crawler_replay_real_pages():
    from backend.collection.oweidata import SITE, digest, empty_capture, now, read_month
    from backend.verification.audit import BUNDLE, check_source, load_json, verify_snapshot

    # 使用真实快照回放网页翻页动作。独立的实测证据位于 evidence/live。
    class Element:
        def __init__(self, owner, name):
            self.owner, self.name = owner, name

        def locator(self, child):
            return Element(self.owner, self.name + " " + child)

        def wait_for(self, **kwargs):
            pass

        def input_value(self):
            return "2026" if self.name == "#selYear" else self.owner.month

        def select_option(self, value):
            self.owner.month = value

        def fill(self, value):
            self.owner.pending = int(value)

        def click(self):
            self.owner.page = self.owner.pending

        def all_inner_texts(self):
            return ["排名", "车型名称", "销售量(辆)", "厂商", "售价(万元)", "时间"]

        def count(self):
            return 0

        def inner_text(self):
            data = self.owner.data
            return {
                "#crkCur": str(self.owner.page),
                "#crkTotal": str(data["total"]),
                ".pg-info": f"共 {data['total']} 条 · 每页 20 条 · 共 {data['page_count']} 页",
            }[self.name]

        def evaluate_all(self, code):
            start = (self.owner.page - 1) * 20
            return [
                [str(r[1]), r[2], str(r[3]), r[4], r[5], "2026年" + self.owner.month]
                for r in self.owner.data["rows"][start : start + 20]
            ]

    class FakePage:
        data: dict
        url = SITE
        ok = True
        status = 200
        page = 1
        month = "10月"

        def on(self, *args):
            pass

        def set_default_timeout(self, *args):
            pass

        def locator(self, name):
            return Element(self, name)

        def goto(self, *args, **kwargs):
            return self

        def wait_for_timeout(self, n):
            pass

        def wait_for_function(self, *args, **kwargs):
            pass

        def expect_response(self, *args):
            return self

        def __enter__(self):
            self.value = self
            return self

        def __exit__(self, *args):
            pass

    for month in ["2026-10", "2026-05"]:
        page = FakePage()
        page.data = load_json(BUNDLE / (month + ".json"))
        out = empty_capture(month)
        read_month(page, out, lambda x: None, pause=0)
        out["finished"] = now()
        check_source(out, month)
        assert out["rows"] == page.data["rows"]
        assert verify_snapshot(dict(out), month)["evidence"] == "visible_cells"
        missing = {**out, "requests": out["requests"][:-1]}
        assert verify_snapshot(missing, month)["status"] == "failed"
        assert "page_count" in out
        final_request = {"page": out["page_count"], "time": out["pages"][-1]["at"]}
        out["requests"].append({**final_request, "status": 503})
        assert verify_snapshot(dict(out), month)["status"] == "failed"
        out["requests"].append({**final_request, "status": 200})
        assert verify_snapshot(dict(out), month)["status"] == "verified"
        evidence = out["pages"][0]
        evidence["cells"][0][2] = "0"
        assert "可见文本摘要" in verify_snapshot(dict(out), month)["message"]
        evidence["cells_sha256"] = digest(evidence["cells"])
        result = verify_snapshot(dict(out), month)
        assert result["status"] == "failed" and "可见文本与销量记录" in result["message"]


def test_empty_result_is_not_a_zero_sale_or_network_failure(monkeypatch, client, register_login):
    from backend.verification.audit import BUNDLE, load_json

    _, admin = register_login(admin=True)

    def replay(month, report):
        return load_json(BUNDLE / "2026-11.json")

    def trigger():
        with db_conn() as c:
            idx = c.execute("INSERT INTO ev_runs(state) VALUES('运行中')").lastrowid
        assert update_center.LOCK.acquire(False)
        update_center.execute(idx, "next", "检查")
        return client.get("/api/update-center/summary", headers=admin).json()

    monkeypatch.setattr(update_center, "collect", replay)
    a = trigger()
    assert a["jobs"][0]["state"] == "暂无数据" and a["next_capture"] == "2026-11"
    assert a["versions"]["extended"] == "2026-10"
    assert len(trigger()["items"]) == len(a["items"])

    def unavailable(month, report):
        return dict(month=month, total=None, rows=[], pages=[], complete=False, error="网络错误")

    monkeypatch.setattr(update_center, "collect", unavailable)
    b = trigger()
    assert b["jobs"][0]["state"] == "失败" and b["next_capture"] == "2026-11"
    assert b["gate"]["sales_pass"]
