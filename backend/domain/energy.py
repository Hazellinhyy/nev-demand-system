"""依据车系、厂商、动力和可用月份作保守判定，日期缺失不能用年款倒推。"""

import argparse
import csv
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from .teacher_schema import BASE_DIR, EMPTY, ROOT, jsonlines, key, safe, writer, year_series

NEV_TYPES = {"纯电动", "插电式混合动力", "增程式", "氢燃料", "新能源（多种动力）"}
KNOWN_ENERGY = NEV_TYPES | {
    "汽油",
    "柴油",
    "油电混合",
    "汽油+48V轻混系统",
    "汽油+24V轻混系统",
    "柴油+48V轻混系统",
    "汽油+CNG",
    "CNG",
    "甲醇混动",
    "汽油电驱",
    "氢燃料电池",
}


def stamp(s):
    m = re.fullmatch(r"((?:19|20)\d\d)[./-]?(0?[1-9]|1[0-2])(?:[./-]\d\d)?", str(s).strip())
    return int(m[1]) * 100 + int(m[2]) if m else None


def series_key(s):
    return key(year_series(str(s))[0])


def compile_archive(out=ROOT / "data/rechecks/energy"):
    out.mkdir(exist_ok=True, parents=True)
    earliest = {}
    for path in ("archive_all.jsonl.gz", "archive.jsonl.gz"):
        for row in jsonlines(BASE_DIR / path):
            f = row["fields"]
            if any(f.get(i, "") in EMPTY for i in ("0", "3", "5")):
                continue
            name = year_series(f["0"])[0]
            maker = f["3"]
            energy = f["5"]
            start = stamp(f.get("6", ""))
            if start is None and f.get("6", "") not in EMPTY:
                continue
            source = "上市月" if start else "历史快照月"
            start = start or stamp(row["month"])
            if not start or not name:
                continue
            idx = (key(name), key(maker), energy)
            rec = (
                start,
                source,
                row["month"],
                row["code"],
                name,
                maker,
                energy,
                row["filename"],
                row["col"],
            )
            if idx not in earliest or rec < earliest[idx]:
                earliest[idx] = rec
    with writer(out / "能源证据.csv") as fp:
        w = csv.writer(fp)
        w.writerow(
            [
                "生效月",
                "依据",
                "存档月",
                "配置编号",
                "车系",
                "厂商",
                "能源类型",
                "存档文件",
                "存档列",
            ]
        )
        for k, r in sorted(earliest.items()):
            w.writerow([safe(str(x)) for x in r])


@lru_cache(maxsize=1)
def archive():
    with (BASE_DIR / "能源证据.csv").open(encoding="utf-8-sig", newline="") as f:
        return tuple(
            (
                key(r["车系"]),
                key(r["厂商"]),
                r["能源类型"],
                int(r["生效月"]),
                r["依据"] + " #" + r["配置编号"],
            )
            for r in csv.DictReader(f)
        )


def timelines(specs, approved, with_archive=True):
    grouped = defaultdict(dict)

    def add(n, m, e, start, ref):
        if not start or not n or not m or e in EMPTY or e == "未注明":
            return
        bucket = grouped[n, m]
        if e not in bucket or start < bucket[e][0]:
            bucket[e] = (start, ref)

    if with_archive:
        for r in archive():
            add(*r)
    for r in specs.itertuples():
        add(
            r.base_name,
            key(r.spec_maker),
            r.energy_type,
            stamp(r.launch_date),
            f"主表第{r.Index + 2}行",
        )
    for r in approved:
        f = r["fields"]
        add(
            series_key(f["车型"]),
            key(f["厂商"]),
            f["能源类型"],
            stamp(f.get("上市时间")),
            "在售 #" + str(r.get("spec_id", "")),
        )
    return grouped


def label(frame, specs, approved, resolve, with_archive=True, link_aliases=False, *, reasons=None):
    out = frame.copy()
    groups = timelines(specs, approved, with_archive)
    combined = {}
    if link_aliases:
        from .may_reconcile import ALIASES

        # 保留早期已生效的动力证据。不会把 6 月上市的新动力倒填进 5 月。
        for (name, maker), (new_name, new_maker) in ALIASES.items():
            a = (series_key(name), key(maker))
            b = (series_key(new_name), key(new_maker))
            items = {}
            for ident, display in [
                (a, name + " · " + maker),
                (b, new_name + " · " + new_maker),
            ]:
                for energy, (start, ref) in groups.get(ident, {}).items():
                    if energy not in items or items[energy][0] > start:
                        items[energy] = (start, ref + "（" + display + "）")
            combined[b] = items
        # 只给原件中经成对核验的 14 种组合设置分析名，历史 CSV 的原始写法保持不变。
        before = out.month.lt("2026-05-01")
        ids = out.index[before & out.vehicle.isin({x[0] for x in ALIASES})]
        for i in ids:
            k = (out.at[i, "vehicle"], out.at[i, "maker"])
            if k in ALIASES:
                out.at[i, "vehicle"], out.at[i, "maker"] = ALIASES[k]

    out["base_name"] = out.vehicle.map(series_key)
    labels = []
    notes = []
    for n, m, when in zip(out.base_name, out.maker, out.month.dt.year * 100 + out.month.dt.month):
        records = groups.get((n, key(m)), {})
        if when <= 202605:
            records = combined.get((n, key(m)), records)
        candidates = {
            e: f"{e} {t // 100}-{t % 100:02d} {ref}" for e, (t, ref) in records.items() if t <= when
        }
        energy = resolve(candidates) if candidates else "未匹配"
        labels.append(energy)
        # 原因单独随快照保存，不改变原始判定、证据文字或用于版本摘要的建模列。
        if reasons is not None:
            if not candidates:
                reasons.append("early" if records else "no_evidence")
            elif energy == "多种能源/待核验":
                reasons.append("multiple")
            else:
                reasons.append(None if energy in KNOWN_ENERGY else "unknown")
        notes.append(
            " / ".join(candidates.values())
            or ("早于已有证据" if records else "缺车系、厂商或时间证据")
        )
    out["energy_type"] = labels
    out["energy_note"] = notes
    if link_aliases:
        month = out.month.eq("2026-05-01")
        for label, mask in [
            (
                "五月同销量组按网页排序",
                month & out["rank"].between(601, 609) & out["rank"].ne(607),
            ),
            ("五月去除重复 ID.7 后据网页补入比亚迪e2", month & out["rank"].eq(607)),
            (
                "五月车型及厂商对照",
                month & out.vehicle.isin({v[0] for v in ALIASES.values()}),
            ),
        ]:
            out.loc[mask, "energy_note"] = label + " · " + out.loc[mask, "energy_note"]
        from .history_clean import notes

        evidence = notes()
        out["energy_note"] = [
            (evidence.get((m, int(i)), "") + " · " + text if (m, int(i)) in evidence else text)
            for m, i, text in zip(out.month.dt.strftime("%Y-%m"), out["rank"], out.energy_note)
        ]
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "data/rechecks/energy")
    compile_archive(parser.parse_args().output)
