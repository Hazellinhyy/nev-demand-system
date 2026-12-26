"""补证可复核，并且不影响归档、公开口径和预测输入。"""

import csv
import io

from backend.domain.energy_review import SOURCES, supplementary
from backend.domain.teacher_schema import BASE_DIR, key
from backend.services import market_service as market

URL = "/api/data-quality/energy-review"


def rows(response):
    assert response.status_code == 200
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))


def test_review_snapshot_is_separate_and_reconciles(client, register_login):
    _, admin = register_login(admin=True)
    _, viewer = register_login()
    params = {"version_digest": market.EXTENDED.version_digest}
    assert client.get(URL, params=params).status_code == 401
    assert client.get(URL, params=params, headers=viewer).status_code == 403
    for version, expected in (
        ("baseline", [68641, 45681, 299, 387, 6123, 16151, 43367065, 316097, 1754380]),
        ("extended", [71717, 48161, 298, 436, 6563, 16259, 48318643, 315697, 1943686]),
    ):
        headers = {**admin, "X-NEV-Version": version}
        quality = client.get("/api/data-quality", headers=headers).json()
        digest = quality["provenance"]["version_digest"]
        result = client.get(URL, params={"version_digest": digest}, headers=headers).json()
        assert result["version_key"] == version
        assert result["sources"] == SOURCES
        assert result["summary"]["matched"] == quality["coverage"]["matched_rows"]
        fields = [
            "rows",
            "matched",
            "direct",
            "alias",
            "group",
            "pending",
            "nev_sales",
            "direct_nev_sales",
            "alias_nev_sales",
        ]
        assert [result["summary"][k] for k in fields] == expected
        assert result["total"] == expected[0] - expected[1]
        assert sum(g["rows"] for g in result["gaps"]) == result["summary"]["pending"]
        assert all(sum(m[k] for k in fields[1:6]) == m["rows"] for m in result["monthly"])
        for k in fields + ["sales"]:
            assert sum(m[k] for m in result["monthly"]) == result["summary"][k]
        after = client.get("/api/data-quality", headers=headers).json()
        assert after["coverage"] == quality["coverage"]
        assert after["provenance"]["version_digest"] == digest


def test_evidence_at_month_and_filtered_exports(client, register_login, monkeypatch):
    _, admin = register_login(admin=True)
    headers = {**admin, "X-NEV-Version": "extended"}
    params = {"version_digest": market.EXTENDED.version_digest}

    def get(**kwargs):
        return client.get(URL, params={**params, **kwargs}, headers=headers)

    assert get(version_digest="0" * 64).status_code == 409
    assert get(start="2024-05", end="2024-04").status_code == 400
    assert get(kind="matched").status_code == 422
    assert get(review_digest="0" * 64).status_code == 409
    direct = get(q="深蓝S07", kind="direct").json()
    assert direct["total"] == 13
    assert direct["summary"]["direct_nev_sales"] == 89182
    assert direct["items"][0]["proposed"] == "新能源（多种动力）"
    assert "#63178" in direct["items"][0]["evidence"]
    trace = direct["items"][0]["trace"]
    with (BASE_DIR / "实采来源索引.csv").open(encoding="utf-8-sig", newline="") as stream:
        sources = [r for r in csv.DictReader(stream) if r["配置编号"] in {"63178", "63417"}]
    assert len(sources) == 2
    for source in sources:
        assert source["采集时间"] in trace and source["来源"] in trace
        assert f"第{source['实采表行号']}行" in trace
        assert f"第{source['网页列序号（含字段列）']}列" in trace
    assert get(q="欧拉黑猫", end="2021-07").json()["summary"]["alias"] == 0
    assert get(q="智界R7", end="2024-11", kind="alias").json()["items"][0]["proposed"] == "纯电动"
    assert (
        get(q="智界R7", start="2024-12", kind="alias").json()["items"][0]["proposed"]
        == "新能源（多种动力）"
    )
    group = get(q="卡罗拉", kind="group").json()["items"]
    assert group and all(r["proposed"] == "非新能源（未拆分）" for r in group)
    assert get(q=".*").json()["summary"]["matched_rate"] is None

    opts = dict(
        q="理想L6",
        start="2024-04",
        end="2024-06",
        kind="alias",
        sort="month",
        order="asc",
        page_size=1,
    )
    result = get(**opts).json()
    assert result["total"] == 3
    assert len(result["items"]) == 1
    assert "2024-04" in result["items"][0]["evidence"]
    assert "#59697" in result["items"][0]["evidence"]
    opts["review_digest"] = result["review_digest"]
    assert get(**opts, page=999).json()["page"] == 3
    detail = rows(get(**opts, page=2, fmt="records.csv"))
    assert [r["月份"] for r in detail] == ["2024-04", "2024-05", "2024-06"]
    assert all(r["试算能源"] == "增程式" for r in detail)
    assert all("能源证据.csv 第2891行" in r["来源定位"] for r in detail)
    assert sum(int(r["销量（辆）"]) for r in detail) == result["summary"]["alias_nev_sales"]
    opts["kind"] = "pending"
    assert get(**opts).json()["total"] == 0
    monthly = rows(get(**opts, fmt="monthly.csv"))
    assert len(monthly) == 3
    assert all(r["正式新能源（辆）"] == "0" for r in monthly)
    assert [r["别名假设新增新能源（辆）"] for r in monthly] == [r["销量（辆）"] for r in detail]
    assert monthly[0]["补证试算摘要"] == result["review_digest"]
    monkeypatch.setitem(SOURCES, "车型目录.csv", "0" * 64)
    assert get(**opts).status_code == 503


def test_archive_trace_disambiguates_reused_configuration_codes():
    _, _, locations = supplementary()
    for maker, line, month in (("二一二越野车", 3, "202606"), ("北京汽车制造厂", 4, "202409")):
        trace = locations[key("212 T01"), key(maker), "汽油", 202408, "上市月 #67591"]
        assert f"第{line}行，存档月 {month}" in trace


def test_pending_gaps_use_all_scoped_rows_not_just_current_page(client, register_login):
    _, admin = register_login(admin=True)
    headers = {**admin, "X-NEV-Version": "extended"}
    params = {"version_digest": market.EXTENDED.version_digest, "kind": "pending", "page_size": 1}

    def get(**kwargs):
        return client.get(URL, params={**params, **kwargs}, headers=headers)

    assert get(gap="wrong").status_code == 400
    assert get(kind="direct", gap="early").status_code == 400
    pending = get().json()
    groups = {g["key"]: g for g in pending["gaps"]}
    assert groups["early"]["rows"] == 8005
    assert groups["missing"]["rows"] == 3356
    assert groups["early"]["rows"] + groups["missing"]["rows"] == 11361
    assert pending["total"] == sum(g["rows"] for g in groups.values()) == 16259
    params["review_digest"] = pending["review_digest"]
    early = get(gap="early").json()
    assert early["summary"] == pending["summary"] and early["gaps"] == pending["gaps"]
    assert early["total"] == groups["early"]["rows"] and len(early["items"]) == 1
    row = early["items"][0]
    assert row["month"] == "2016-12" and row["vehicle"] == "哈弗H6"
    assert "2017-04" in row["evidence"] and "第1201行" in row["trace"]
    assert row["proposed"] is None and row["gap"] == "early"
    missing = get(gap="missing").json()["items"][0]
    assert not missing["trace"] and missing["proposed"] is None
    opts = dict(gap="early", q="哈弗H6", start="2016-01", end="2017-06")
    scoped = get(**opts).json()
    detail = rows(get(**opts, fmt="records.csv", page=3))
    reason = next(g for g in scoped["gaps"] if g["key"] == "early")
    assert len(detail) == scoped["total"] == reason["rows"] > 1
    assert sum(int(d["销量（辆）"]) for d in detail) == reason["sales"]
    for d in detail:
        assert d["试算能源"] == ""
        assert d["待核验原因"] == d["原因筛选"] == reason["label"]
        assert int(d["范围内全部销量记录行数"]) == scoped["summary"]["rows"]
        assert int(d["范围内待核验行数"]) == scoped["summary"]["pending"]
    assert rows(get(**opts, fmt="monthly.csv")) == rows(
        get(**{**opts, "gap": ""}, fmt="monthly.csv")
    )
