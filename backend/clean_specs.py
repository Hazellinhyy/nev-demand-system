"""按名称、配置编号和各字段证据重建主表。交付文件不含旧表单元格。"""

import csv
import gzip
import hashlib
import json
import re
from collections import Counter, defaultdict
from contextlib import ExitStack

from .full_catalog import read
from .teacher_schema import (
    BASE_DIR,
    EMPTY,
    HEAD,
    ROOT,
    compact,
    dumpjson,
    gbrow,
    jsonlines,
    key,
    safe,
    valuekey,
    writer,
)

CLEAN = "汽车之家_清洗主表.csv"


def agree(i, a, b):
    return a not in EMPTY and b not in EMPTY and valuekey(i, a) == valuekey(i, b)


def consistency(f):
    """冲突时不猜测。组合尺寸与分项无法相符时，删除组合字段并报告。"""
    issues = []
    if 15 in f:
        dims = re.fullmatch(r"(\d+)[x×*](\d+)[x×*](\d+)", key(f[15]))
        if dims and any(
            i in f and f[i].strip().isdigit() and f[i].strip() != dims[i - 20]
            for i in (21, 22, 23)
        ):
            f.pop(15)
            issues.append((15, "长宽高不一致，撤下组合值并保留分项供核对"))
    for i in (11, 16, 17, 19, 20, 21, 22, 23, 24):
        if i in f and re.fullmatch(r"-?\d+(?:\.\d+)?", f[i]) and float(f[i]) <= 0:
            f.pop(i)
            issues.append((i, "物理量非正，留空"))
    if all(str(f.get(i, "")).isdigit() for i in (21, 24)) and int(f[24]) >= int(f[21]):
        f.pop(24)
        issues.append((24, "轴距不小于车长，留空"))
    if all(str(f.get(i, "")).isdigit() for i in (19, 20)) and int(f[19]) > int(f[20]):
        f.pop(20)
        issues.append((20, "满载质量小于整备质量，留空"))
    return issues


def reconcile(old, web, history):
    f = {}
    flags = []
    kinds = Counter()
    for i in sorted(web.keys() | history.keys()):
        a, b, c = old.get(i, ""), web.get(i, ""), history.get(i, "")
        if i == 2 or (b in EMPTY and c in EMPTY):
            continue
        if agree(i, b, c):
            v = b
            method = "网页及存档"
        elif b in EMPTY:
            v = c
            method = "历史快照"
        elif c in EMPTY:
            v = b
            method = "网页快照"
        elif agree(i, a, c):
            v = c
            method = "原值与存档相符"
        elif agree(i, a, b):
            v = b
            method = "原值与网页相符"
        else:
            flags.append((i, "两快照不一致且无法确认，留空"))
            continue
        if "<span" in v or v.lstrip().startswith(("=", "@")):
            flags.append((i, "不可用内容，留空"))
            continue
        f[i] = v
        kinds[method] += 1
    flags.extend(consistency(f))
    return f, flags, kinds


def rebuild(out=ROOT / "data/rechecks/full"):
    facts = json.loads((out / "facts.json").read_text(encoding="utf8"))
    checks = read(out / "checks.json.gz")
    arc = {
        (a["code"], key(a["fields"]["0"])): a
        for a in jsonlines(BASE_DIR / "archive.jsonl.gz")
    }
    names = defaultdict(set)
    for r in checks:
        if r[4]:
            names[r[4]].add(key(r[1]))
    count = Counter()
    stats = Counter()
    energy = Counter()
    origins = Counter()
    reasons = Counter()
    found = {}
    columns = Counter()
    changes = Counter()
    fills = Counter()
    missing = Counter()
    examples = []
    cases = []
    with ExitStack() as stack:

        def sheet(name, head, encoding="utf-8-sig"):
            w = csv.writer(stack.enter_context(writer(out / name, encoding)))
            w.writerow(head)
            return w

        dest = sheet(CLEAN, HEAD, "gb18030")
        log = sheet(
            "清洗去向.csv",
            [
                "输入行",
                "车型",
                "配置编号",
                "处理",
                "主表行",
                "依据",
                "有效列",
                "替换",
                "补全",
                "留空",
                "来源",
                "存档月",
                "存档文件",
                "原列",
            ],
        )
        fixes = sheet(
            "修正明细.csv",
            [
                "输入行",
                "主表行",
                "配置编号",
                "车型",
                "列号",
                "字段",
                "处理",
                "来源或原因",
            ],
        )
        valid = sheet(
            "清洗字段统计.csv", ["序号", "教师字段", "有效值", "替换", "补全", "未沿用"]
        )
        issues = sheet(
            "质量异常.csv", ["输入行", "主表行", "配置编号", "车型", "字段", "说明"]
        )
        for r, (o, fields, mask) in zip(
            checks, jsonlines(out / "pairs.jsonl.gz"), strict=True
        ):
            line, name, yr, source, code = r[:5]
            ar = arc.get((code, key(name)))
            old = {int(i): v for i, v in o.items()}
            w = {int(i): v for i, v in fields.items()} if source == "网页参数" else {}
            h = {int(i): v for i, v in ar["fields"].items()} if ar else {}
            label = (
                "网页与历史" if w and h else "网页" if w else "历史" if h else "缺证"
            )
            reason = ""
            if not w and not h:
                reason = source + "待核"
            elif len(names[code]) > 1:
                reason = "同编号多名称待核"
            elif code in found:
                reason = "重复编号合并"
            fields_out = {}
            edited = added = cleared = 0
            seq = ""
            if not reason:
                fields_out, flags, _ = reconcile(old, w, h)
                if key(fields_out.get(0, "")) != key(name):
                    raise ValueError("名称未核实")
                reason = "纳入主表"
                seq = len(found) + 2
                found[code] = seq
                origins[label] += 1
                for i, why in flags:
                    issues.writerow([line, seq, code, safe(name), HEAD[i], why])
                    reasons[why] += 1
                for i in sorted(fields_out.keys() | old.keys()):
                    a = old.get(i, "")
                    b = fields_out.get(i, "")
                    if b not in EMPTY:
                        columns[i] += 1
                        if a in EMPTY:
                            fills[i] += 1
                            added += 1
                        elif not agree(i, a, b):
                            changes[i] += 1
                            edited += 1
                            src = (
                                "双快照"
                                if agree(i, w.get(i, ""), h.get(i, ""))
                                else "网页"
                                if agree(i, b, w.get(i, ""))
                                else "历史"
                            )
                            fixes.writerow(
                                [
                                    line,
                                    seq,
                                    code,
                                    safe(name),
                                    i + 1,
                                    HEAD[i],
                                    "采用公开来源值",
                                    src,
                                ]
                            )
                    elif a not in EMPTY:
                        missing[i] += 1
                        cleared += 1
                energy[fields_out.get(5, "未注明")] += 1
                stats.update(
                    edited=edited,
                    added=added,
                    omitted=cleared,
                    cells=len(fields_out),
                    changed_rows=int(edited > 0),
                )
                dest.writerow(gbrow(fields_out))
                if name.startswith(("Model Y 2024款", "星愿 2024款", "小米SU7 2024款")):
                    examples.append(
                        [line, seq, name, fields_out.get(11), fields_out.get(16)]
                    )
            if reason == "重复编号合并":
                seq = found[code]
            count[reason] += 1
            log.writerow(
                [
                    line,
                    safe(name),
                    code,
                    reason,
                    seq,
                    label,
                    len(fields_out),
                    edited,
                    added,
                    cleared,
                    r[15],
                    ar["month"] if ar else "",
                    safe(ar["filename"]) if ar else "",
                    ar["col"] if ar else "",
                ]
            )
            cases.append(
                [
                    line,
                    name,
                    code,
                    reason,
                    seq,
                    label,
                    len(fields_out),
                    edited,
                    added,
                    cleared,
                    r[15],
                    ar["month"] if ar else "",
                ]
            )
            # 摘要明细不能包含旧值。
            r[6] = ""
        for i, n in enumerate(HEAD):
            valid.writerow([i + 1, n, columns[i], changes[i], fills[i], missing[i]])
    if len(found) == 0:
        raise ValueError("没有可验证配置")
    meta = dict(
        rows=len(found),
        removed=len(checks) - len(found),
        status=count,
        origins=origins,
        metrics=stats,
        energy=energy,
        columns=len([i for i in columns if columns[i]]),
        examples=examples,
        sha256=hashlib.sha256((out / CLEAN).read_bytes()).hexdigest(),
        power=changes[11],
        energy_change=changes[5],
        issues=reasons,
    )
    facts["clean"] = meta
    facts.pop("examples", None)
    dumpjson(out / "facts.json", facts)
    for name, rows in [("checks", checks), ("cases", cases)]:
        with gzip.open(out / (name + ".json.gz"), "wt", encoding="utf8") as handle:
            handle.write(compact(rows))
    (out / "pairs.jsonl.gz").unlink()
    # 逐车型仅发布匹配结果、来源及统计。
    p = out / "逐车型核验.csv"
    with p.open(encoding="utf-8-sig", newline="") as f:
        head = next(csv.reader(f))
    with writer(p) as f:
        table = csv.writer(f)
        table.writerow(head[:6] + head[7:])
        for r in checks:
            table.writerow([safe(str(x)) for x in (r[:6] + r[7:])])
    return meta
