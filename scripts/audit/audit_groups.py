"""从原始工作簿、网页分页和公开档案独立重建 53 组差异，默认写入隔离目录。"""

import argparse, csv, json, base64
from collections import Counter, defaultdict
from pathlib import Path
from scripts.paths import add_report_dir, report_path
from backend.core.files import file_sha256
from backend.verification.audit import (
    ROOT,
    BASEHASH,
    BOOK,
    BUNDLE,
    history_rows,
    load_json,
    csv_data,
    check_source,
)
from backend.collection import oweidata as ow
from backend.domain.may_reconcile import repair_history, ALIASES
from backend.domain.history_clean import EVIDENCE as E, execute
from scripts.capture.capture_history import targets, CATEGORIES, INPUT


def require(ok, why):
    if not ok:
        raise ValueError(why)


def verified(p):
    d = load_json(p)
    require(d.pop("sha256") == ow.digest(d), str(p) + " 摘要不符")
    return d


def live(month, section):
    path = E if section == "carall" else E / section
    snap = verified(path / (month + ".json"))
    require(
        snap["source"] == ow.SITE.rsplit("/", 1)[0] + "/" + section
        and snap["month"] == month
        and snap["headers"] == ow.COLUMNS,
        month + " 公开页来源",
    )
    if snap["state"] == "年份受限":
        require(
            not snap["pages"] and "免费用户" in snap["message"] and month < "2026",
            month + " 返回受限页",
        )
        return snap, []
    require(
        snap["state"] == "已读"
        and snap["pages"]
        and all(q[-1] == 200 for q in snap["requests"]),
        month + " 访问状态",
    )
    rows = []
    for pg in snap["pages"]:
        start = (pg["page"] - 1) * snap["size"] + 1
        r = [ow.parse_row(x, month) for x in pg["visible"]]
        require(
            [x[1] for x in r]
            == list(range(start, min(start + snap["size"], snap["total"] + 1)))
            and ow.digest(r) == pg["sha256"],
            month + " 分页明细",
        )
        rows.extend(r)
    return snap, rows


def original():
    require(file_sha256(BOOK) == BASEHASH, "教师原始文件版本不匹配")
    buckets = defaultdict(list)
    for r in repair_history(history_rows()):
        buckets[r[0]].append(r)
    for m in range(6, 11):
        month = f"2026-{m:02d}"
        snap = load_json(BUNDLE / (month + ".json"))
        check_source(snap, month)
        buckets[month] = snap["rows"]
    require(len(buckets) == 142, "缺月")
    return buckets


# 仅在同一销量组比较历史写法，绝不将名称映射扩大到全库。
def name(s, maker):
    return {
        ("领克01 EM-P", "领克"): "领克01新能源",
        ("红旗国耀", "一汽红旗"): "红旗金葵花国耀",
    }.get((s, maker), s)


def build(out, report_dir=None):
    tasks = targets()
    archive = verified(E / "archive.json")
    sources = archive["months"]
    pc = load_json(E / "pcauto.json")
    originals = original()
    codes = defaultdict(set)
    for rows in originals.values():
        for r in rows:
            if r[6] and r[2]:
                codes[r[2], r[4]].add(r[6])
    with INPUT.open(encoding="utf-8-sig", newline="") as fp:
        listed = {
            (r["年月"], r["车型"], r["厂商"], r["涉及排名"], r["排名销量"])
            for r in csv.DictReader(fp)
        }
    require(len(listed) == 53 and len(tasks) == 36, "检查清单有变")
    rules = {}
    results = []
    months = []
    removed = []
    trace = []
    whole = []
    recovered = 0
    for m, rows in sorted(originals.items()):
        ow.validate(rows, m, len(rows))
        rule = {"input": ow.digest(rows), "edits": {}, "notes": {}}
        patches = rule["edits"]
        grouped = defaultdict(list)
        by_volume = defaultdict(list)
        for row in rows:
            if not row[2] or not row[4]:
                require(
                    not row[2] and not row[4] and str(row[-1]) in ("0", "28956", ""),
                    m + " 未预期的单字段缺失",
                )
                patches[str(row[1])] = None
                removed.append(row + ["缺少车型、厂商，未分配给任何车系"])
            else:
                grouped[row[2], row[4]].append(row)
            by_volume[row[3]].append(row)
        pairs = [pair for pair in grouped.values() if len(pair) > 1]
        require(bool(pairs) == (m in tasks), m + " 重复集合改变")
        if pairs:
            main, web = live(m, "carall")
            visible = defaultdict(set)
            if web:
                require(main["total"] == len(rows), m + " 页总量")
                for section in CATEGORIES:
                    displayed = web if section == "carall" else live(m, section)[1]
                    for z in displayed:
                        visible[z[2], z[4], z[3]].add((section, z[1], z[5]))
                for z in web:
                    require(z[3] == rows[z[1] - 1][3], m + " 原榜销量改变")
            dfile = E / "dcd" / (m + ".json")
            d = load_json(dfile) if dfile.is_file() else {}
            aux = d.get("rows", []) if not d.get("estimated") else []
            if m == "2023-11":
                require(
                    d["month"] == m
                    and d["git_blob"] == "610f333c84561243c61cc2f83f72aacce96fef9f"
                    and pc["奕泽IZOA"]["monthly"][10] == 350,
                    "奕泽对照",
                )
                compare = [[r[4], r[1], r[3], r[2], ""] for r in aux if r[2] == 350]
                require({r[1] for r in compare} == {"奕泽IZOA", "蔚来EC7"}, "350辆对照")
                source = "懂车帝月档及太平洋汽车"
                method = "仅核对目标销量组"
            else:
                other = sources[m]
                require(
                    other["sales"] == [x[3] for x in rows], m + " 同月逐位销量不一致"
                )
                compare = other["rows"]
                source = (
                    "鸥维总榜及分榜、车型月档"
                    if web
                    else ("车型月档 CSV" if other["archive"] else "分车型历史表 Sheet1")
                )
                method = f"整月 {len(rows)} 个销量值逐位一致"
            months.append(
                [
                    m,
                    len(pairs),
                    main["state"],
                    source,
                    method,
                    main["finished"],
                    main.get("message", ""),
                ]
            )
            ties = defaultdict(list)
            for pair in pairs:
                require(len(pair) == 2, m + " 非双行组合")
                a, b = pair
                desc = (
                    m,
                    *ALIASES.get((a[2], a[4]), (a[2], a[4])),
                    f"{a[1]} / {b[1]}",
                    f"{a[3]} / {b[3]}",
                )
                require(desc in listed, str(desc))
                listed.remove(desc)
                if a[3] == b[3]:
                    require(
                        a[2:] == b[2:] and (a[1] - 1) // 50 != (b[1] - 1) // 50,
                        m + " 非跨页同值",
                    )
                    ties[a[3]].append(pair)
                else:
                    require(
                        all(z[6] for z in pair) and a[6] != b[6] and a[5] != b[5],
                        m + " 不同编号校验",
                    )
                    for z in pair:
                        require(
                            sum(q[1:4] == [z[2], z[4], z[3]] for q in compare) == 1,
                            m + " 分项未找到",
                        )
                    primary, secondary = sorted(
                        pair, key=lambda r: int(r[6]), reverse=True
                    )
                    require(
                        (int(primary[6]), int(secondary[6]))
                        in [(129643, 127847), (128198, 126122)],
                        m + " 未知编号",
                    )
                    note = "同一名称有两个来源编号。按编号区分，未推断年款或合并销量。"
                    if m == "2020-08":
                        note += (
                            "原第230名在历史表同销量组列第229，另一个编号的销量也相符。"
                        )
                    if "2023-01" <= m <= "2023-05":
                        require(
                            pc["红旗H5"]["monthly"][int(m[-2:]) - 1] == primary[3],
                            m + " 红旗H5月表",
                        )
                        note += "太平洋汽车 H5 月表与 129643 一致。"
                    new = secondary.copy()
                    new[2] += f"〔原表ID {new[6]}〕"
                    patches[str(new[1])] = new
                    results.append(
                        [
                            m,
                            "编号分列",
                            a[2],
                            a[4],
                            a[1],
                            b[1],
                            a[3],
                            b[3],
                            a[6],
                            b[6],
                            primary[2],
                            primary[3],
                            new[2],
                            new[4],
                            new[3],
                            new[6],
                            source,
                            note,
                        ]
                    )
            for n, sets in ties.items():
                old = by_volume[n]
                known = {name(row[2], row[4]) for row in old}
                pool = {}
                for pos, car, maker, sales, price in compare:
                    if sales == n and car and car not in known:
                        pool[car, maker] = (pos, price)
                require(
                    len(pool) == len(sets) == len(old) - len(known),
                    m + f" {n} 辆缺口无法唯一补齐 {pool}",
                )
                extra = set()
                if visible:
                    extra = {(x, y) for x, y, v in visible if v == n and x not in known}
                    require(extra == set(pool), m + " 分榜与整月档案候选不一致")
                for (a, b), ((car, maker), (pos, price)) in zip(
                    sorted(sets, key=lambda p: p[1][1]), pool.items()
                ):
                    require(
                        not any(z[2] == car for z in rows), m + " 本月已存在 " + car
                    )
                    refs = visible.get((car, maker, n), set())
                    detail = (
                        "档案月内行 " + str(pos)
                        if m != "2023-11"
                        else "懂车帝第404位，太平洋汽车同月350辆"
                    )
                    if refs:
                        require(len({r[2] for r in refs}) == 1, m + " 报价冲突")
                        price = next(iter(refs))[2]
                        detail += "。鸥维 " + "、".join(
                            f"{s} #{p}" for s, p, _ in sorted(refs)
                        )
                    if m in ("2019-07", "2020-03"):
                        detail += "。两表各有不同的重复项，取同销量组车型并集"
                    if len(sets) > 1:
                        detail += "。同销量组整体补齐，不代表一对一原名次"
                    if price in ("0.00-0.00", "0.00 - 0.00", "-", "—", None):
                        price = ""
                    ids = codes[car, maker]
                    code = next(iter(ids)) if m <= "2026-05" and len(ids) == 1 else ""
                    if code:
                        detail += "。ID 来自原表同车同厂唯一编号"
                    new = [m, b[1], car, n, maker, price, code]
                    patches[str(b[1])] = new
                    results.append(
                        [
                            m,
                            "补齐车型",
                            a[2],
                            a[4],
                            a[1],
                            b[1],
                            n,
                            n,
                            a[6],
                            b[6],
                            a[2],
                            n,
                            car,
                            maker,
                            n,
                            code,
                            source,
                            detail,
                        ]
                    )
                    recovered += n
        final = execute(rows, rule)
        whole.extend(final)
        if patches:
            rule["output"] = ow.digest(final)
            rules[m] = rule
            j = 0
            for r in rows:
                tag = str(r[1])
                q = patches.get(tag, r)
                if not q:
                    continue
                after = final[j]
                j += 1
                if tag in patches:
                    label = (
                        "同名按原表编号分列"
                        if q[6] and q[6] == r[6]
                        else "同销量组补齐 · " + source
                    )
                    rule["notes"][str(j)] = label
                if after != r:
                    trace.append(
                        r + after[1:] + [rule["notes"].get(str(j), "去除无名行后顺延")]
                    )
    require(
        not listed and len(results) == 53 and len(removed) == 26 and recovered == 10342,
        "任务数量或合计有变",
    )
    require(len(whole) == 71728, "输出规模有变")
    out.mkdir(exist_ok=True, parents=True)

    def save(f, head, items):
        (out / f).write_bytes(csv_data([head] + items))

    head = "年月 处理 原车型 原厂商 原排名A 原排名B 原销量A 原销量B 原IDA 原IDB 结果车型一 销量一 结果车型二 厂商二 销量二 编号二 主核对来源 核验说明".split()
    results.sort(key=lambda x: (x[0], x[4]))
    high = [r for r in whole if r[3] >= 100000]
    require(
        sorted([r[0], r[2], r[3]] for r in high) == archive["high"], "极值旁证不一致"
    )
    save(
        "历史高值观察.csv",
        ow.FIELDS + ["处理依据"],
        [
            r
            + [
                "高值复核前原值，仅作证据。最终处理见 evidence/high_sales/45条高值核验.csv"
            ]
            for r in high
        ],
    )
    save("53组核验明细.csv", head, results)
    save(
        "36个月取证清单.csv",
        "年月 组数 鸥维状态 对照来源 覆盖 访问结束时间 网页提示".split(),
        months,
    )
    save("未计入的无名行.csv", ow.FIELDS + ["原因"], removed)
    save(
        "处理前后行号对照.csv",
        ow.FIELDS + ["处理后" + s for s in ow.FIELDS[1:]] + ["变更"],
        trace,
    )
    value = {"months": rules, "groups": len(results), "dataset": ow.digest(whole)}
    (out / "plan.json").write_text(
        json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(
        "plan",
        ow.digest(value),
        "rows",
        len(whole),
        "sum",
        sum(r[3] for r in whole),
        "removed",
        sum(r[3] for r in removed),
        Counter(r[1] for r in results),
    )
    template = ROOT / "docs/history_template.html"
    if template.exists():
        page = (
            template.read_text(encoding="utf8")
            .replace(
                "/*ROWS*/",
                json.dumps(results, ensure_ascii=False).replace("<", r"\u003c"),
            )
            .replace(
                "/*MONTHS*/",
                json.dumps(months, ensure_ascii=False).replace("<", r"\u003c"),
            )
            .replace(
                "/*CSV*/",
                base64.b64encode((out / "53组核验明细.csv").read_bytes()).decode(),
            )
        )
        report_path(report_dir or out, "历史销量_53组逐月核验.html").write_text(
            page, encoding="utf8"
        )
    return value


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, default=ROOT / "data/rechecks/groups")
    add_report_dir(p)
    args = p.parse_args()
    build(args.output, args.report_dir)
