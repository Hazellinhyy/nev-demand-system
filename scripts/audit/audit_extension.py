"""在独立临时数据库复核配置及销量自动入库结果。默认输出到 data/rechecks/extension。"""

import argparse
import csv
import io
import json
from collections import Counter
from pathlib import Path

import pandas as pd

from backend.core.database import db_conn
from backend.core.version_context import ACTIVE
from scripts.paths import RECHECKS
from scripts.snapshot import isolated_snapshot


def experiment(out):
    from backend.domain.teacher_schema import dumpjson, writer
    from backend.services import market_service as m
    from backend.services import spec_service as sc
    from backend.services.quality_service import get_data_quality

    out.mkdir(parents=True, exist_ok=True)
    examples = [
        "星愿",
        "小米SU7",
        "Model Y",
        "哪吒U",
        "大众ID.7 VIZZION",
        "比亚迪e2",
        "星途ES",
        "AION i60",
    ]
    detail = []
    multirank = []

    def check(stage, mode):
        token = ACTIVE.set(mode)
        try:
            d = m.view()
            data = get_data_quality()
            e = m.filtered_sales("新能源汽车")
            cutoff = d.month.max()
            current = d[d.month.eq(cutoff)]
            cols = ["vehicle", "maker", "month"]
            multi = d.loc[d.duplicated(cols, keep=False)]
            if stage in ("清洗基线", "自动更新版"):
                baseline_end = m.get_raw_sales().month.max()
                for key, part in multi.groupby(cols):
                    if not isinstance(key, tuple) or len(key) != len(cols):
                        raise ValueError("多排名核验必须按车型、厂商和月份分组")
                    vehicle, maker, month = key
                    if not isinstance(month, pd.Timestamp):
                        raise ValueError("销量核验月份无效")
                    if stage == "自动更新版" and month <= baseline_end:
                        continue
                    multirank.append(
                        [
                            stage,
                            vehicle,
                            maker,
                            month.strftime("%Y-%m"),
                            " / ".join(str(int(x)) for x in part["rank"]),
                            " / ".join(str(int(x)) for x in part.sales),
                            int(part.sales.sum()),
                            "按排名原样留存，合计可能重复计量",
                        ]
                    )
                fields = [
                    "month",
                    "rank",
                    "vehicle",
                    "maker",
                    "sales",
                    "energy_type",
                    "energy_note",
                ]
                sample: pd.DataFrame = d.loc[d["vehicle"].isin(examples), fields]
                for month, rank, vehicle, maker, sales, energy, note in sample.sort_values(
                    by=cols
                ).itertuples(index=False, name=None):
                    detail.append(
                        [
                            stage,
                            month.strftime("%Y-%m"),
                            int(rank),
                            vehicle,
                            maker,
                            int(sales),
                            energy,
                            note,
                        ]
                    )
            stats = Counter()
            series = {}
            for v, part in e.groupby("vehicle"):
                series_v = part.groupby("month").sales.sum().sort_index()
                idx = pd.DatetimeIndex(series_v.index).to_period("M").to_numpy(dtype="int64")
                size = 1
                while size < len(idx) and idx[-size] - idx[-size - 1] == 1:
                    size += 1
                last = series_v.index.max()
                if v in examples:
                    series[v] = dict(months=size, last=last.strftime("%Y-%m"))
                if last == cutoff and size >= 8:
                    stats["可外推"] += 1
                if last == cutoff and size >= 22:
                    stats["可对比及外推"] += 1
                if last < cutoff and size >= 8:
                    stats["末月滞后且至少8月"] += 1
            return dict(
                rows=len(d),
                resolved=data["energy_matched_rows"],
                percent=data["energy_match_rate"],
                nev=len(e),
                latest=current.month.max().strftime("%Y-%m"),
                latest_rows=len(current),
                latest_resolved=int(current.energy_type.isin(m.KNOWN_ENERGY).sum()),
                latest_nev=int(current.energy_type.isin(m.NEV_TYPES).sum()),
                vehicles=int(e.vehicle.nunique()),
                thresholds=stats,
                examples=series,
            )
        finally:
            ACTIVE.reset(token)

    results: dict[str, object] = {"清洗基线": check("清洗基线", "baseline")}
    with db_conn() as c:
        stats = sc.summary(c)
        assert not c.execute("select 1 from ev_snapshots where state='待审核'").fetchone()
    counts = dict(applied=stats["active"], skipped=stats["issues"])
    results["自动更新版"] = check("自动更新版", "extended")
    assert results["清洗基线"] == check("复核", "baseline")
    assert len(m.get_raw_sales()) == 68641 and len(m.get_extended_sales()) == 71717
    count = 0
    for row in csv.reader(io.StringIO(sc.export_specs().decode("gb18030"), newline="")):
        assert len(row) == 1689
        count += 1
    assert count - 1 == len(m.get_specs_df()) + m.get_approved_spec_count()
    for f, head, rows in [
        (
            "示例车系逐月判定.csv",
            [
                "版本",
                "销量月",
                "排名",
                "车系",
                "厂商",
                "销量",
                "能源类别",
                "依据与生效月",
            ],
            detail,
        ),
        (
            "多排名月清单.csv",
            ["版本", "车型", "厂商", "年月", "涉及排名", "排名销量", "月合计", "处理"],
            multirank,
        ),
    ]:
        with writer(out / f) as fp:
            w = csv.writer(fp)
            w.writerow(head)
            w.writerows(rows)
    results.update(
        note="随包快照在临时数据库自动校验并入库。车型门槛统计按新能源样本最近连续月份计算，并未对所有车系逐一拟合。",
        pages=stats["checked"],
        config_changes=counts,
        merged=count - 1,
    )
    dumpjson(out / "分阶段覆盖率.json", results)
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=RECHECKS / "extension",
    )
    args = parser.parse_args()
    with isolated_snapshot():
        experiment(args.output)
