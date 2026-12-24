"""将随包网页提取物导入空数据库后导出。不会读取或写入用户正在运行的数据库。"""

import argparse
import collections
import csv
import hashlib
import io
import json
from pathlib import Path

from backend.core.database import db_conn
from scripts.paths import RECHECKS, ROOT, directory_url
from scripts.snapshot import isolated_snapshot


def generate(out):
    from backend.services import market_service as m
    from backend.services.quality_service import get_data_quality
    from backend.services import spec_service as sc
    from backend.services.update_service import history_csv
    from backend.domain.teacher_schema import HEAD, compact, writer
    from backend.verification.audit import FIELDS
    from backend.domain.history_clean import notes
    from backend.domain.may_reconcile import ALIASES, certificate

    aliases = {v[0]: " ".join(k) for k, v in ALIASES.items()}
    revised = certificate()[0]
    from backend.domain.param_data import key

    out.mkdir(exist_ok=True, parents=True)
    files = {}

    def verify_and_save(name, data, encoding, header, total):
        stream = csv.reader(io.StringIO(data.decode(encoding), newline=""))
        assert next(stream) == header
        names = set()
        count = 0
        for row in stream:
            assert len(row) == len(header)
            if len(header) == 1689:
                assert row[0] and key(row[0]) not in names
                names.add(key(row[0]))
            count += 1
        assert count == total
        (out / name).write_bytes(data)
        files[name] = dict(
            rows=count,
            columns=len(header),
            encoding=encoding,
            sha256=hashlib.sha256(data).hexdigest(),
        )

    verify_and_save(
        "车型月销量_2015-01至2026-10.csv",
        history_csv(),
        "utf-8-sig",
        FIELDS,
        71717,
    )
    verify_and_save(
        "新能源预测样本_七列.csv",
        history_csv(nev_only=True),
        "utf-8-sig",
        FIELDS,
        17014,
    )
    verify_and_save(
        "汽车之家_全部已入库配置.csv", sc.export_specs(), "gb18030", HEAD, 23064
    )
    (out / "校验摘要.json").write_text(
        json.dumps(files, ensure_ascii=False, indent=2), encoding="utf8"
    )
    with db_conn() as c:
        info = sc.summary(c)
        with writer(out / "在售配置异常.csv") as fp:
            w = csv.writer(fp)
            w.writerow(
                ["车系", "车系编号", "异常配置数", "自动校验说明", "快照时间", "来源"]
            )
            for r in info["items"]:
                if not r["issue"]:
                    continue
                _, pg = sc.page_for(c, r["id"])
                w.writerow(
                    [r["name"], r["sid"], r["issue"], r["note"], r["ts"], pg["url"]]
                )
    quality = get_data_quality()
    assert quality["sales_rows"] == 71717 and quality["energy_matched_rows"] == 48161
    d = m.filtered_sales("新能源汽车")
    assert (
        len(d) == 17014
        and d.sales.max() < 100000
        and not d.duplicated(["month", "vehicle", "maker"]).any()
    )
    cutoff = d.month.max()
    entries = []
    for name, part in d.groupby("vehicle"):
        sums = part.groupby("month").sales.sum().sort_index()
        idx = sums.index.to_period("M").asi8
        n = 1
        while n < len(idx) and idx[-n] - idx[-n - 1] == 1:
            n += 1
        months = sums.index[-n:].strftime("%Y-%m").tolist()
        volume = list(map(int, sums.values[-n:]))
        if sums.index.max() < cutoff:
            state = "仅回测" if n >= 22 else "观测滞后"
        else:
            state = "可外推及对比" if n >= 22 else "可外推" if n >= 8 else "样本不足"
        tags = "、".join(sorted(set(part[part.month == sums.index[-1]].maker)))
        entries.append([name, tags, state, months, volume])
    entries.sort(key=lambda r: (r[3][-1], r[4][-1]), reverse=True)
    assert (
        len(entries) == 706 and sum(r[2].startswith("可外推") for r in entries) == 264
    )
    with writer(out / "新能源车系可用月份.csv") as fp:
        w = csv.writer(fp)
        w.writerow(
            ["车系", "末月厂商", "时间条件", "连续期起", "末月", "月数", "末月销量"]
        )
        w.writerows(
            [
                [r[0], r[1], r[2], r[3][0], r[3][-1], len(r[3]), r[4][-1]]
                for r in entries
            ]
        )
    with writer(out / "分析用销量与能源依据.csv") as fp:
        w = csv.writer(fp)
        w.writerow(
            ["年月", "排名", "车型", "销量", "厂商", "能源类别", "依据与生效月", "来源"]
        )
        for row in m.view().sort_values(["month", "rank"]).itertuples():
            period = row.month.strftime("%Y-%m")
            source = "教师月表" if period <= "2026-05" else "鸥维网页"
            if period < "2026-05" and (row.vehicle, row.maker) in ALIASES.values():
                source = "教师月表 · 分析名已关联"
            if period == "2026-05":
                pos = int(row.rank)
                if pos >= 601:
                    source = "鸥维并列组复核" if pos != 607 else "鸥维两次复采补入"
                elif (row.vehicle, row.maker) in ALIASES.values():
                    source = "教师销量 · 鸥维名称对照"
                assert (row.vehicle, int(row.sales), row.maker) == tuple(
                    revised[pos - 1][2:5]
                )
            source = notes().get((period, int(row.rank)), source)
            w.writerow(
                [
                    period,
                    int(row.rank),
                    row.vehicle,
                    int(row.sales),
                    row.maker,
                    row.energy_type,
                    row.energy_note,
                    source,
                ]
            )
    template = (ROOT / "docs/overview_template.html").read_text(encoding="utf8")
    target = out.parent / "打开即看.html"
    target.write_text(
        template.replace("/*SNAPSHOT*/", compact(entries).replace("<", r"\u003c"))
        .replace("/*ROOT*/", directory_url(target, ROOT))
        .replace("/*FILES*/", directory_url(target, out).rstrip("/"))
        .replace("/*ALIASES*/", compact(aliases)),
        encoding="utf8",
    )
    print(files, collections.Counter(e[2] for e in entries))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=RECHECKS / "snapshot/结果数据"
    )
    args = parser.parse_args()
    with isolated_snapshot("extended"):
        generate(args.output.resolve())
