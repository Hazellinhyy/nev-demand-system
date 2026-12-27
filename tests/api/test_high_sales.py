import pytest

from backend.services import market_service as market


def test_high_rebuild_evidence(tmp_path):
    from backend.collection.oweidata import digest
    from backend.domain.high_sales import DIR, EXPECTED
    from backend.verification.audit import load_json
    from scripts.audit.audit_high import build

    build(tmp_path)
    assert digest(load_json(tmp_path / "decisions.json")) == EXPECTED
    for name in (
        "45条高值核验.csv",
        "六车型逐月核验.csv",
        "全部销量复核明细.csv",
        "江南TT核验.csv",
        "月度变动.csv",
        "重排位置.csv",
        "decisions.json",
    ):
        assert (tmp_path / name).read_bytes() == (DIR / name).read_bytes()
    assert (tmp_path / "历史销量_45条高值核验.html").read_bytes() == (
        DIR.parents[1] / "reports" / "历史销量_45条高值核验.html"
    ).read_bytes()


def test_high_exports(client, register_login):
    from backend.domain.high_sales import DIR

    _, admin = register_login(admin=True)
    _, visitor = register_login()
    for path, filename in [
        ("high-sales", "45条高值核验.csv"),
        ("six-models", "六车型逐月核验.csv"),
        ("audited-sales", "全部销量复核明细.csv"),
    ]:
        url = "/api/update-center/" + path + ".csv"
        assert client.get(url, headers=visitor).status_code == 403
        assert client.get(url, headers=admin).content == (DIR / filename).read_bytes()


def test_high_targets_cover_originals():
    import csv
    from collections import Counter

    from backend.domain.high_sales import DIR
    from backend.domain.history_clean import EVIDENCE

    def read(f):
        with f.open(encoding="utf-8-sig") as fp:
            return list(csv.reader(fp))[1:]

    raw = read(EVIDENCE / "历史高值观察.csv")
    records = read(DIR / "45条高值核验.csv")
    assert sorted((r[0], r[1], r[2], r[3], r[4], r[6]) for r in raw) == sorted(
        (r[1], r[5], r[2], r[6], r[3], r[4]) for r in records
    )
    assert len(records) == 45 and len({r[1] for r in records}) == 22
    assert Counter(r[7] for r in records) == {"修正": 37, "剔除": 8}
    assert all(len(set(r[13].split(" | "))) >= 2 for r in records)
    assert {r[2] for r in records if r[7] == "剔除"} == {"奥丁"}
    assert sum(int(r[8]) for r in records if r[8]) == 264296


def test_every_checked_sale_and_exclusion():
    import csv

    from backend.domain.high_sales import DIR

    with (DIR / "全部销量复核明细.csv").open(encoding="utf-8-sig") as fp:
        records = list(csv.reader(fp))[1:]
    assert len(records) == 143
    for frame in (market.RAW_SALES, market.get_extended_sales()):
        obs = {
            (month.strftime("%Y-%m"), vehicle, maker): (sales, rank, note)
            for month, vehicle, maker, sales, rank, note in frame.loc[
                frame.month.dt.year <= 2016,
                ["month", "vehicle", "maker", "sales", "rank", "energy_note"],
            ].itertuples(index=False, name=None)
        }
        for row in records:
            key = (row[1], row[2], row[3])
            if row[7] == "剔除":
                assert key not in obs and row[8:10] == ["", ""]
            else:
                assert obs[key][:2] == (int(row[8]), int(row[9]))
                if row[7] == "修正":
                    assert "历史销量复核" in obs[key][2]


def test_high_does_not_modify_unrelated_values():
    from backend.domain.high_sales import release, rerank
    from backend.domain.history_clean import baseline
    from scripts.audit.audit_groups import original

    months = original()
    final = baseline()
    for m, patch in release()["months"].items():
        rows = months[m]
        out = rerank(rows, patch)
        assert [tuple(x) for x in out] == [x for x in final if x[0] == m]
        old = {(r[2], r[4], str(r[6])): r for r in rows}
        changed = {tuple(e["key"]): e["new"] for e in patch["edits"]}
        for r in out:
            k = (r[2], r[4], str(r[6]))
            before = old.pop(k)
            assert r[3] == changed.get(k, before[3])
            assert r[5:] == before[5:]
        assert set(old) == {k for k, v in changed.items() if v is None}


def test_high_rejects_modified_source():
    from backend.domain.high_sales import release, rerank
    from scripts.audit.audit_groups import original

    month = "2015-01"
    original_rows = original()[month]
    patch = release()["months"][month]
    broken = [r[:] for r in original_rows]
    broken[0][3] += 1
    with pytest.raises(ValueError, match="内容已变化"):
        rerank(broken, patch)
    with pytest.raises(ValueError, match="无效的销量变更"):
        rerank(original_rows, {**patch, "edits": patch["edits"] * 2})
