import pytest

from backend.services import update_worker as update_center
from backend.core.database import db_conn
from backend.core.version_context import ACTIVE
from backend.services import forecast_service
from backend.services import market_service as market


def test_may_before_after_and_unchanged_history(client, register_login):
    import csv
    import io

    from backend.verification.audit import history_rows, teacher
    from backend.domain.may_reconcile import certificate, repair_history

    rows, moves = certificate()
    raw = history_rows()
    revised = repair_history(raw)
    assert len(raw) == len(revised) == 68678
    assert len([a for a, b in zip(raw, revised) if a != b]) == 23
    assert all(a == b for a, b in zip(raw, revised) if a[0] != "2026-05")
    assert teacher()[599][2:] == teacher()[602][2:]
    assert moves[606] == 603 and moves[601] == 608 and len(moves) == 8
    assert [rows[i - 1][2] for i in (600, 603, 607)] == [
        "大众ID.7 VIZZION",
        "星纪元 ET",
        "比亚迪e2",
    ]
    assert len({(r[2], r[4]) for r in rows}) == 609
    assert sum(r[3] for r in rows) == 1522225
    _, admin = register_login()
    data = client.get("/api/update-center/history.csv", headers=admin).content.decode(
        "utf-8-sig"
    )
    assert [r for r in csv.reader(io.StringIO(data)) if r[0] == "2026-05"] == [
        list(map(str, r)) for r in rows
    ]
    for frame in [market.RAW_SALES, market.get_extended_sales()]:
        part = frame[frame.month.eq("2026-05")].sort_values("rank")
        assert list(zip(part.vehicle, part.maker, part.sales, part.price_range)) == [
            (r[2], r[4], r[3], r[5]) for r in rows
        ]
        assert part[part.vehicle == "比亚迪e2"].sales.sum() == 1


def test_may_detail_download_and_roles(client, register_login):
    import csv
    import io

    _, admin = register_login()
    _, viewer = register_login()
    url = "/api/update-center/compare.csv?mode=release"
    assert client.get(url, headers=viewer).status_code == 403
    body = client.get(url, headers=admin).content
    rows = list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))
    from collections import Counter

    assert Counter(r["类别"] for r in rows) == {
        "仅售价": 61,
        "车型或厂商": 14,
        "同销量调序": 8,
        "重复与缺项": 1,
    }
    assert len({r["原排名"] for r in rows}) == 84


def test_independent_may_visible_columns():
    from backend.verification.audit import BUNDLE, load_json, teacher
    from backend.domain.may_reconcile import EVIDENCE, certificate, independent

    copy = load_json(EVIDENCE / "2026-05_独立复采.json")
    web = independent(copy)
    assert web == load_json(BUNDLE / "2026-05.json")["rows"]
    assert sum(x == y for x, y in zip(teacher(), web)) == 525
    final = certificate()[0]
    assert sum(list(x) == y for x, y in zip(final, web)) == 541
    assert all(list(x[:5]) == y[:5] for x, y in zip(final, web))
    assert final[1][5] == "26.35 - 31.35" and web[1][5] == "26.35 - 36.90"
    copy["display"][0]["price"][1] = "26.35 - 37.00"
    with pytest.raises(ValueError):
        independent(copy)


def test_tie_cannot_hide_repeated_models():
    from backend.verification.audit import BUNDLE, load_json, teacher
    from backend.domain.may_reconcile import prepare, same_allocation

    rows = load_json(BUNDLE / "2026-05.json")["rows"]
    assert same_allocation(rows)
    rows[-1][2:], rows[-2][2:] = rows[-2][2:], rows[-1][2:]
    assert same_allocation(rows)
    rows[-1][2:] = rows[-2][2:]
    assert not same_allocation(rows)
    with pytest.raises(ValueError):
        prepare(teacher(), rows)


def test_prior_alias_query_and_new_month_kept_distinct():
    m = ACTIVE.set("extended")
    try:
        assert forecast_service._series_for_vehicle("星纪元 ES", "新能源汽车").equals(
            forecast_service._series_for_vehicle("星途ES", "新能源汽车")
        )
        assert len(forecast_service._series_for_vehicle("星途ES", "新能源汽车")) == 35
        assert len(forecast_service._series_for_vehicle("AION i60", "新能源汽车")) == 12
        assert forecast_service._series_for_vehicle("魏牌 高山", None).iloc[-1] == 364
        assert forecast_service._series_for_vehicle("魏牌 高山新能源", None).iloc[-1] == 6103
        assert forecast_service._series_for_vehicle("比亚迪e2", None).loc["2026-05-01"] == 1
    finally:
        ACTIVE.reset(m)


def test_future_ties_detected_without_manual_review():
    from backend.verification.audit import BUNDLE, load_json
    from backend.domain.may_reconcile import boundary_duplicates

    snap = load_json(BUNDLE / "2026-09.json")
    assert boundary_duplicates(snap) == [(399, 401), (597, 601), (598, 602)]
    with db_conn() as c:
        c.execute("DELETE FROM ev_snapshots WHERE month='2026-09'")
        idx = update_center.add_snapshot(c, snap, "联网测试")
        assert update_center.ingest_months(c) == 0
        state, note = c.execute(
            "SELECT state,note FROM ev_snapshots WHERE id=?", (idx,)
        ).fetchone()
        assert state == "异常隔离" and "跨页重复" in note
