"""离线可重跑。逐页留痕，按编号去重，严格区分直接来源、历史参考与缺证。"""

import csv
import gzip
import hashlib
import json
import shutil
from collections import Counter, defaultdict
from contextlib import ExitStack

from ..core.config import get_specs_file
from ..collection.full_catalog import read
from ..collection.oweidata import digest, now
from ..domain.param_data import KEYS, catalog_map, key, load_fixture, project, read_clean
from ..domain.teacher_schema import (
    BASE_DIR,
    EMPTY,
    HEAD,
    INDEX,
    ORIGINAL_SHA,
    ROOT,
    compact,
    convert,
    dumpjson,
    gbrow,
    jsonlines,
    safe,
    valuekey,
    writer,
    year_series,
)

SOURCES = ["网页参数", "历史包", "仅目录", "多编号", "未定位"]
CODES = "EDLRBU"
KEYCOLS = [INDEX[h] for h in KEYS]


def package(src, out=ROOT / "data/rechecks/full"):
    """压缩网页提取物。保留所有目录项、配置页矩阵、异常及摘要。"""
    out.mkdir(exist_ok=True, parents=True)
    if (src / "catalogue.json").is_file():
        shutil.copyfile(src / "catalogue.json", out / "catalogue.json")
    else:
        dumpjson(out / "catalogue.json", load_fixture("catalogue"))
    with gzip.open(out / "pages.jsonl.gz", "wt", encoding="utf8", compresslevel=4) as f:
        for kind in ["brands2", "sale", "pages"]:
            for p in sorted((src / kind).glob("*.json.gz")):
                d = read(p)
                if kind == "pages" and (src / "replayed" / p.name).is_file():
                    parsed = read(src / "replayed" / p.name)
                    if d.get("html_sha256") == parsed.get("html_sha256"):
                        d = parsed
                f.write(compact([kind, p.name.split(".")[0], d]) + "\n")


def pages(src):
    for k, tag, d in jsonlines(src / "pages.jsonl.gz"):
        if digest({a: b for a, b in d.items() if a != "sha256"}) != d["sha256"]:
            raise ValueError("原始记录摘要不符 " + tag)
        yield k, tag, d


def state(i, a, b):
    if a in EMPTY:
        return "B" if b in EMPTY else "R"
    if b in EMPTY:
        return "L"
    return "E" if a == b or valuekey(i, a) == valuekey(i, b) else "D"


def decision(pool):
    if not pool:
        return "未定位", None
    if len(pool) != 1:
        return "多编号", None
    v = next(iter(pool.values()))
    return v[0], v


def full_name(v, idx):
    # 有些商用车只列年款简称。只有编号和年款尾串同时相符才从网页目录取前缀。
    if idx and year_series(v)[0] == "" and key(v) == key(year_series(idx[2])[2]):
        return idx[2]
    return v


def audit(
    src=BASE_DIR,
    out=ROOT / "data/rechecks/full",
    progress=print,
    include_sample=True,
    reference=None,
):
    out.mkdir(parents=True, exist_ok=True)

    def read_reference():
        if reference is None:
            yield from read_clean()
        else:
            with reference.open(encoding="gb18030", newline="") as f:
                yield from csv.reader(f)

    baseline = hashlib.sha256((reference or get_specs_file()).read_bytes()).hexdigest()

    if reference is not None and baseline != ORIGINAL_SHA:
        raise ValueError("核验输入与原始摘要不一致")
    if out.resolve() == BASE_DIR.resolve():
        raise ValueError("离线重算请使用单独输出目录")
    cat = catalog_map(json.loads((src / "catalogue.json").read_text(encoding="utf8")))
    stats = Counter()
    labels = set()
    id_groups = defaultdict(list)
    recs = read_reference()
    next(recs)
    target = Counter()
    names = set()
    repeats = Counter()
    shared = defaultdict(Counter)
    years = Counter()
    for r in recs:
        if len(r) != len(HEAD):
            raise ValueError("基准行宽异常")
        target[key(r[0])] += 1
        names.add(r[0])
        years[year_series(r[0])[1]] += 1
        repeats[hashlib.sha256(compact(r).encode()).digest()] += 1
        shared[hashlib.sha256(compact(r[3:]).encode()).digest()][r[0]] += 1
    common = [v for v in shared.values() if len(v) > 1]
    facts = dict(
        teacher=sum(target.values()),
        literal=len(names),
        normalized=len(target),
        duplicate=sum(target.values()) - len(repeats),
        shared_groups=len(common),
        shared_rows=sum(sum(v.values()) for v in common),
        vectors=len(shared),
        years=years,
        series=len(cat),
        baseline=baseline,
        reference="教师原表" if reference else "清洗主表",
    )
    progress("核对原站目录及配置编号")
    series_seen = set()
    visited = set()
    tagids = set()
    sid_active = set()
    verified = set()
    observations = []
    with writer(out / "页面清单.csv") as f, writer(out / "车型目录.csv") as fc:
        w = csv.writer(f)
        w.writerow(
            [
                "类型",
                "目标",
                "HTTP",
                "结果",
                "记录数",
                "读取时间",
                "来源",
                "正文SHA256",
                "提取物SHA256",
            ]
        )
        wc = csv.writer(fc)
        wc.writerow(
            ["车系编号", "配置编号", "车型", "厂商指导价(元)", "来源分组", "来源"]
        )
        for k, tag, d in pages(src):
            observations.append(d["observed"])
            klass = {
                "brands2": ("字母表" if tag.isalpha() else "品牌报价"),
                "sale": "停售年款",
                "pages": "参数页",
            }[k]
            err = d.get("error") or (
                "未完成渲染" if k == "pages" and not d.get("rows") else ""
            )
            result = err or ("转停售页" if d.get("sold_redirect") else "已读")
            n = (
                len(d.get("ids", []))
                if k == "pages" and not err
                else len(d.get("rows", []))
            )
            w.writerow(
                [
                    klass,
                    tag,
                    d.get("http"),
                    safe(result),
                    n,
                    d["observed"],
                    d["url"],
                    d.get("html_sha256"),
                    d["sha256"],
                ]
            )
            stats[klass] += 1
            if err:
                stats[klass + "异常"] += 1
            if d.get("sold_redirect"):
                stats["转停售页"] += 1
            if k == "pages":
                if not err:
                    tagids.update(d["ids"])
                continue
            if klass == "字母表":
                verified.update(x[0] for x in d.get("rows", []))
                continue
            if klass == "品牌报价":
                visited.add(tag.split("_")[0])
            if k == "sale":
                series_seen.add(tag)
            for row in d.get("rows", []):
                sid, code, trim, price = [tag] + row if k == "sale" else row
                name = (cat[sid][1] + " " + trim) if sid in cat else trim
                status = "停售" if k == "sale" else "在售"
                record = (sid, code, name, price, status, d["url"])
                wc.writerow([safe(v) for v in record])
                if sid not in cat:
                    stats["目录外条目"] += 1
                    continue
                if k != "sale":
                    sid_active.add(sid)
                stats[status] += 1
                id_groups[code].append(record)
    if series_seen != set(cat) or verified - visited:
        raise ValueError("目录未尝试完，不发布本轮结果")
    facts.update(
        brands=len(verified),
        brand_visits=len(visited),
        touched=len(series_seen),
        start=min(observations),
        end=max(observations),
        active_series=len(sid_active),
        directory_ids=len(id_groups),
        batch_ids=len(tagids),
    )
    byid = {
        i: v[0]
        for i, v in id_groups.items()
        if len({(row[0], key(row[2])) for row in v}) == 1
    }
    facts["dir_conflict"] = len(id_groups) - len(byid)
    pool = defaultdict(dict)
    hits = defaultdict(set)
    suffix = defaultdict(set)

    def push(source, code, fields, link, loc):
        name = fields[0]
        clean = key(name)
        if clean not in target:
            return
        hits[source].add(clean)
        box = pool[clean]
        if code not in box or SOURCES.index(source) < SOURCES.index(box[code][0]):
            box[code] = (source, code, fields, link, loc)

    for i, (sid, code, n, p, st, url) in byid.items():
        push("仅目录", i, {0: n, 1: p}, url, st + "目录")
        trim = key(year_series(n)[2])
        if len(trim) > 7:
            suffix[trim].add(i)
    config = set()
    details = Counter()
    live_name = {}
    with ExitStack() as stack:

        def sheet(name, header, enc="utf-8-sig"):
            w = csv.writer(stack.enter_context(writer(out / name, enc)))
            w.writerow(header)
            return w

        export = sheet("实采参数_教师列.csv", HEAD, "gb18030")
        index = sheet(
            "实采来源索引.csv",
            [
                "实采表行号",
                "配置编号",
                "车型",
                "来源",
                "采集时间",
                "网页列序号（含字段列）",
                "有效字段",
                "目录同编号名称",
                "处理",
            ],
        )

        def ingest(code, fields, url, at, j, sample=False):
            desc = byid.get(code)
            old = fields.get(0, "")
            n = full_name(old, desc)
            if old in EMPTY:
                if desc and fields.get(1) not in EMPTY and fields.get(1) == desc[3]:
                    n = desc[2]
                    stats["同编号同价格补齐名称"] += 1
                else:
                    n = ""
            if not n:
                stats["无名称"] += 1
                return
            fields[0] = n
            if code in config:
                stats["重复配置列"] += 1
                return
            config.add(code)
            live_name[code] = n
            if sample:
                stats["前次参数补充"] += 1
            if desc and key(n) != key(desc[2]):
                stats["目录参数名不一致"] += 1
            note = (
                "同编号同指导价目录名称"
                if old in EMPTY
                else "目录补齐车系名"
                if old != n
                else "原参数名称"
            )
            export.writerow(gbrow(fields))
            index.writerow(
                [
                    len(config) + 1,
                    code,
                    safe(n),
                    url,
                    at,
                    j,
                    sum(v not in EMPTY for v in fields.values()),
                    safe(desc[2]) if desc else "",
                    note,
                ]
            )
            push("网页参数", code, fields, url, at + " 第" + str(j) + "列")
            details[year_series(n)[1] or "无年款"] += 1

        progress("导出各个配置的教师列，保留来源索引")
        for k, tag, d in pages(src):
            if k != "pages" or not d.get("rows"):
                continue
            labels.update(r[0] for r in d["rows"])
            for j, code in enumerate(d["ids"], 1):
                fields, _ = convert(d["rows"], j)
                ingest(code, fields, d["url"], d["observed"], j + 1)
        if include_sample:
            for part in ("current", "historical"):
                for page in load_fixture(part):
                    for j, rec in enumerate(project(page), 2):
                        ingest(
                            rec["spec_id"],
                            {INDEX[h]: v for h, v in rec["fields"].items()},
                            rec["source"],
                            rec["at"],
                            j,
                            True,
                        )
        facts.update(
            configs=len(config),
            config_years=details,
            sample=include_sample,
            dir_no_config=len(set(id_groups) - config),
            dir_with_config=len(set(id_groups) & config),
        )
        arc = json.loads((BASE_DIR / "archive.json").read_text(encoding="utf8"))
        for rec in jsonlines(BASE_DIR / "archive.jsonl.gz"):
            fields = {int(i): v for i, v in rec["fields"].items()}
            month = rec["month"]
            push(
                "历史包",
                rec["code"],
                fields,
                "https://github.com/swoiow/autohome/tree/"
                + arc["ref"]
                + "/vaults/"
                + month,
                month + " " + rec["filename"] + " 第" + str(rec["col"]) + "列",
            )
        facts.update(
            archive_months=len(arc["months"]),
            archive_files=sum(m["read"] for m in arc["months"]),
            archive_codes=arc["codes"],
            archive_declared=sum(m["declared"] for m in arc["months"]),
            archive_best=max(arc["months"], key=lambda a: a["teacher_rows"]),
        )
        facts["independent"] = {
            s: sum(target[n] for n in group) for s, group in hits.items()
        }
        facts["candidates"] = len(pool)
        progress("逐行核对" + facts["reference"] + "，生成每个单元格的核验状态")
        pairs = sheet("对照源_按教师行序.csv", HEAD, "gb18030")
        grid = sheet("逐字段状态矩阵.csv", HEAD, "gb18030")
        w = sheet(
            "逐车型核验.csv",
            [
                "原表行号",
                "车型",
                "年款",
                "来源类别",
                "配置编号",
                "原表同名行数",
                "教师指导价",
                "对照指导价",
                "一致E",
                "不同D",
                "仅教师L",
                "仅来源R",
                "双方缺值B",
                "无唯一来源U",
                "七项均相同",
                "网页或历史包",
                "定位",
                "候选编号（不采用）",
                "原因或提示",
                "原始字符串完全相同",
            ],
        )
        allpairs = stack.enter_context(
            gzip.open(out / "pairs.jsonl.gz", "wt", encoding="utf8", compresslevel=3)
        )
        fw = sheet(
            "字段统计.csv",
            [
                "列序",
                "教师字段",
                "一致E",
                "不同D",
                "仅教师L",
                "仅来源R",
                "双方缺值B",
                "无唯一来源U",
                "教师有效",
                "网页直接可比",
                "网页直接相同",
                "历史包可比",
                "历史包相同",
            ],
        )
        src_counts = Counter()
        by_source = defaultdict(Counter)
        totals = [Counter() for h in HEAD]
        entries = []
        teacher_read = read_reference()
        next(teacher_read)
        for line, r in enumerate(teacher_read, 2):
            n = r[0]
            k = key(n)
            yr = year_series(n)[1]
            options = pool.get(k, {})
            s, sel = decision(options)
            src_counts[s] += 1
            alternate = ""
            note = ""
            code = url = loc = ""
            fields = {}
            old = {i: v for i, v in enumerate(r) if v}
            for i, v in old.items():
                if v not in EMPTY:
                    totals[i]["teacher"] += 1
            if sel:
                _, code, fields, url, loc = sel
                mask = ["B"] * len(HEAD)
                for i in old.keys() | fields.keys():
                    value = state(i, old.get(i, ""), fields.get(i, ""))
                    mask[i] = value
                    if value != "B":
                        totals[i][value] += 1
                    if value in "ED":
                        totals[i][s + "All"] += 1
                        totals[i][s + "Eq"] += int(value == "E")
                if s == "仅目录":
                    note = "仅名称和指导价可核，目录不含参数"
                elif s == "历史包":
                    note = "第三方存档，当前网页无同名参数"
                    if code in live_name:
                        stats["历史包同号异名"] += 1
                        note = "存档同号，网页现名为 " + live_name[code]
                elif target[k] > 1:
                    note = "原表同名，保留各行"
            else:
                mask = ["U"] * len(HEAD)
                if options:
                    alternate = "|".join(sorted(options))
                    note = "同名多编号，暂停关联"
                else:
                    guesses = suffix.get(key(year_series(n)[2]), set())
                    if len(guesses) == 1:
                        alternate = next(iter(guesses))
                        note = "年款尾串相同，车系名称不同，仅提示"
                        stats["疑似改名"] += 1
                    else:
                        note = "可读来源未找到相同全名"
            c = Counter(mask)
            exact = bool(sel) and all(
                r[i] == fields.get(i, "") for i in range(len(HEAD))
            )
            same = bool(sel) and all(mask[i] == "E" for i in KEYCOLS)
            by_source[s].update(c)
            by_source[s]["same7"] += int(same)
            by_source[s]["exact"] += int(exact)
            by_source[s]["equal_effective"] += int(
                bool(sel) and not (c["L"] + c["R"] + c["D"])
            )
            by_source[s]["both_valid_same"] += int(bool(sel) and not c["D"])
            entry = [
                line,
                n,
                yr,
                s,
                code,
                target[k],
                r[1],
                fields.get(1, ""),
                *[c[x] for x in CODES],
                "是" if same else "否" if sel else "",
                url,
                loc,
                alternate,
                note,
                "是" if exact else "否" if sel else "",
            ]
            entries.append(entry)
            w.writerow([safe(str(v)) for v in entry])
            pairs.writerow(gbrow(fields))
            grid.writerow(mask)
            allpairs.write(compact([old, fields, "".join(mask)]) + "\n")
        unverified = src_counts["未定位"] + src_counts["多编号"]
        cols = []
        for i, h in enumerate(HEAD):
            a = totals[i]
            a["U"] = unverified
            a["B"] = len(entries) - unverified - sum(a[j] for j in "EDLR")
            row = [
                i + 1,
                h,
                *[a[x] for x in CODES],
                a["teacher"],
                a["网页参数All"],
                a["网页参数Eq"],
                a["历史包All"],
                a["历史包Eq"],
            ]
            cols.append(row)
            fw.writerow(row)
        facts.update(
            stats=stats,
            coverage={s: src_counts[s] for s in SOURCES},
            source_metrics=by_source,
            teacher_features=sum(v["teacher"] > 0 for v in totals),
            both_features=sum(v["E"] + v["D"] > 0 for v in totals),
            observed_features=len(labels),
            verified=len(entries) - unverified,
            matched_ids=len({r[4] for r in entries if r[4]}),
            computed=now(),
        )
        dumpjson(out / "facts.json", facts)
        for file, item in [("checks", entries), ("columns", cols)]:
            with gzip.open(out / (file + ".json.gz"), "wt", encoding="utf8") as f:
                f.write(compact(item))
    return facts


def crosswalk(out, base=BASE_DIR):
    """所有目录编号按来源分级，保留同号异名，不用历史信息覆盖网页值。"""

    def records(p):
        with (out / p).open(encoding="utf-8-sig", newline="") as f:
            data = csv.reader(f)
            next(data)
            yield from data

    details = {r[1]: (r[2], r[0]) for r in records("实采来源索引.csv")}
    hist = {
        r["code"]: (r["fields"].get("0", ""), r["month"], r["filename"], r["col"])
        for r in jsonlines(base / "archive_all.jsonl.gz")
    }
    seen = set()
    tally = Counter()
    with writer(out / "全目录覆盖明细.csv") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "配置编号",
                "目录车型",
                "分组",
                "目录页",
                "网页参数表行号",
                "网页参数名称",
                "历史包最新可读名称",
                "存档月",
                "文件",
                "原列",
                "证据范围",
            ]
        )
        for sid, i, name, price, status, url in records("车型目录.csv"):
            if i in seen:
                continue
            seen.add(i)
            detail, line = details.get(i, ("", ""))
            n, m, file, j = hist.get(i, ("", "", "", ""))
            label = (
                "网页同号同名"
                if detail and key(detail) == key(name)
                else "历史同号同名"
                if n and key(n) == key(name)
                else "同号异名"
                if detail or n
                else "仅目录"
            )
            tally[label] += 1
            w.writerow(
                [i, name, status, url, line, detail, safe(n), m, safe(file), j, label]
            )
    facts = json.loads((out / "facts.json").read_text(encoding="utf8"))
    facts["all_ids"] = tally
    dumpjson(out / "facts.json", facts)
    return facts


def archive_export(out, base=BASE_DIR):
    with (
        writer(out / "历史存档_教师列.csv", "gb18030") as f,
        writer(out / "历史存档来源索引.csv") as index,
    ):
        w = csv.writer(f)
        w.writerow(HEAD)
        trace = csv.writer(index)
        trace.writerow(
            ["行号", "配置编号", "最近可读月份", "来源文件", "原始列号", "车型"]
        )
        for line, r in enumerate(jsonlines(base / "archive_all.jsonl.gz"), 2):
            w.writerow(gbrow(r["fields"]))
            trace.writerow(
                [
                    line,
                    r["code"],
                    r["month"],
                    safe(r["filename"]),
                    r["col"],
                    safe(r["fields"]["0"]),
                ]
            )
