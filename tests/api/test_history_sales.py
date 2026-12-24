import pytest

from backend.core.version_context import ACTIVE
from backend.services import market_service as market
from backend.services.quality_service import get_data_quality


def test_group_ledger_roles_and_records(client, register_login):
    import csv
    import io

    _, a = register_login()
    _, v = register_login()
    path = "/api/update-center/historical-groups.csv"
    assert client.get(path, headers=v).status_code == 403
    assert (
        client.get("/api/update-center/nev-history.csv", headers=v).status_code == 403
    )
    data = client.get(path, headers=a)
    assert data.status_code == 200
    rows = list(csv.reader(io.StringIO(data.content.decode("utf-8-sig"))))[1:]
    assert len(rows) == 53 and len(set(r[0] for r in rows)) == 36
    assert sum(int(r[14]) for r in rows if r[1] == "补齐车型") == 10342


def test_history_monitored_scopes():
    for mode, frame in [("baseline", market.RAW_SALES), ("extended", market.get_extended_sales())]:
        t = ACTIVE.set(mode)
        try:
            assert get_data_quality()["multi_rank_groups"] == 0
            assert not frame.duplicated(["month", "vehicle", "maker"]).any()
            assert (frame.sales > 0).all()
            for _, part in frame.groupby("month"):
                assert part.sales.is_monotonic_decreasing
                assert list(part["rank"]) == list(range(1, len(part) + 1))
        finally:
            ACTIVE.reset(t)


def test_resolved_history_in_model_and_download(client, register_login):
    import csv
    import io

    from backend.domain.history_clean import baseline

    _, a = register_login()
    data = client.get("/api/update-center/history.csv", headers=a)
    rows = list(csv.reader(io.StringIO(data.content.decode("utf-8-sig"))))[1:]
    assert rows[:68641] == [list(map(str, r)) for r in baseline()]
    assert len(rows) == 71717
    assert sum(int(r[3]) for r in rows) == 263221673
    nev = client.get("/api/update-center/nev-history.csv", headers=a)
    sample = list(csv.reader(io.StringIO(nev.content.decode("utf-8-sig"))))[1:]
    assert len(sample) == 17014 and all(
        len(r) == 7 and 0 < int(r[3]) < 100000 for r in sample
    )
    assert sample == [
        row
        for row, ok in zip(rows, market.get_extended_sales().energy_type.isin(market.NEV_TYPES))
        if ok
    ]
    for month, car, n in [
        ("2019-06", "逸动DT", 3760),
        ("2020-03", "菱智M5EV", 65),
        ("2023-11", "奕泽IZOA", 350),
        ("2024-11", "沃尔沃C40", 2),
        ("2026-08", "领克20", 2),
        ("2026-09", "星瑞L PLUS", 296),
    ]:
        assert [int(r[3]) for r in rows if r[0] == month and r[2] == car] == [n]
        df = market.get_extended_sales()
        rec = df[df.month.eq(month) & df.vehicle.eq(car)]
        assert rec.sales.tolist() == [n] and "同销量组补齐" in rec.energy_note.iloc[0]


def test_distinct_codes_not_summed():
    df = market.get_extended_sales()
    for month, car, other, u, v in [
        ("2023-03", "红旗H5", "127847", 4150, 5293),
        ("2020-08", "秦新能源", "126122", 3029, 1484),
    ]:
        part = df[df.month.eq(month)]
        assert part.loc[part.vehicle.eq(car), "sales"].tolist() == [u]
        assert part.loc[
            part.vehicle.eq(car + "〔原表ID " + other + "〕"), "sales"
        ].tolist() == [v]


def test_wrong_snapshot_cannot_receive_old_repair():
    from backend.verification.audit import BUNDLE, load_json
    from backend.domain.history_clean import clean_month

    rows = load_json(BUNDLE / "2026-09.json")["rows"]
    saved = [r[:] for r in rows]
    assert len(clean_month(rows)) == 624 and rows == saved
    rows[-1][2] = "变动的车型"
    with pytest.raises(ValueError, match="原件已变"):
        clean_month(rows)


def test_duplicate_inside_page_and_invalid_volumes():
    from backend.domain.history_clean import check_unique

    row = ["2027-02", 1, "车系A", 19, "厂商", "3 - 9", ""]
    for car, n in [("车系A", 18), ("车系a ", 19), ("", 1), ("车系B", 0), ("车系B", -2)]:
        with pytest.raises(ValueError):
            check_unique([row, ["2027-02", 2, car, n, "厂商", "", ""]])
    check_unique([row, ["2027-02", 2, "车系B", 19, "厂商", "", ""]])


def test_rebuild_all_groups_from_frozen_evidence(tmp_path):
    from backend.domain.history_clean import EVIDENCE, PLAN_HASH
    from backend.collection.oweidata import digest
    from scripts.audit.audit_groups import build

    data = build(tmp_path)
    assert digest(data) == PLAN_HASH
    for f in (
        "53组核验明细.csv",
        "36个月取证清单.csv",
        "处理前后行号对照.csv",
        "未计入的无名行.csv",
        "历史高值观察.csv",
    ):
        assert (tmp_path / f).read_bytes() == (EVIDENCE / f).read_bytes()


def test_release_input_and_evidence_completeness():
    from backend.verification.audit import load_json
    from backend.domain.history_clean import EVIDENCE

    snaps = [load_json(p) for p in EVIDENCE.glob("????-??.json")]
    assert len(snaps) == 36
    assert sum(s["state"] == "已读" for s in snaps) == 5
    assert sum(s["state"] == "年份受限" and not s["pages"] for s in snaps) == 31
    assert len(list(EVIDENCE.glob("car*/????-??.json"))) == 25
    import csv

    with (EVIDENCE / "未计入的无名行.csv").open(encoding="utf-8-sig") as fp:
        dropped = list(csv.reader(fp))[1:]
    assert len(dropped) == 26 and sum(int(r[3]) for r in dropped) == 2135
