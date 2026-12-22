"""基准列、历史包和原站页面的保守字段映射。所有扩展 CSV 列均由教师表首行定义。"""

import csv
import gzip
import html
import json
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from .param_data import EMPTY, HEAD, key, normalized, safe

ROOT = Path(__file__).resolve().parents[1]
BASE_DIR = ROOT / "evidence/full"
ORIGINAL_SHA = "371cc4a048b0aa6d8a0b92b5f9a5ffd311b15cb8e5ccfb2f43418a85010476f1"

INDEX = {h: i for i, h in enumerate(HEAD)}
KCOUNT = Counter(key(h) for h in HEAD)
NORM = {key(h): i for i, h in enumerate(HEAD) if KCOUNT[key(h)] == 1}
ALIASES = {
    "车型名称": "车型",
    "车型名": "车型",
    "厂商指导价": "厂商指导价(元)",
    "燃油标号": "推荐燃油标号",
}
CUT = re.compile(r"((?:19|20)\d{2}款)")


def compact(record):
    return json.dumps(record, ensure_ascii=False, separators=(",", ":"))


def jsonlines(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)


def dumpjson(path, record):
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")


def writer(path, encoding="utf-8-sig"):
    return path.open("w", encoding=encoding, newline="")


def gbrow(fields):
    row = [""] * len(HEAD)
    for k, v in fields.items():
        row[int(k)] = safe(v)
    return row


@lru_cache(None)
def map_label(label):
    if label in INDEX:
        return INDEX[label]
    trial = re.sub("_[xy]$", "", label)
    trial = ALIASES.get(trial, trial)
    return NORM.get(key(trial))


def convert(rows, j):
    mapped = {}
    extra = {}
    for row in rows:
        name = row[0].strip()
        i = map_label(name)
        v = html.unescape(row[j]).strip().replace("\xa0", " ")
        if not v:
            continue
        if i is None:
            extra[name] = v
            continue
        if i in mapped and mapped[i] != v:
            # 保留车身节的简短结构描述。其余冲突优先第一项有效值。
            if mapped[i] not in EMPTY and (
                HEAD[i] != "车身结构" or v in EMPTY or name.endswith("_x")
            ):
                extra[name + "（另列）"] = v
                continue
            extra[name + "（另列）"] = mapped[i]
        mapped[i] = v
    return mapped, extra


@lru_cache(maxsize=120000)
def valuekey(i, v):
    text = key(normalized(HEAD[i], v))
    if HEAD[i] == "长*宽*高(mm)" and re.fullmatch(r"\d+(?:[×*x]\d+){2}", text):
        return re.sub("[×x]", "*", text)
    return text


def year_series(name):
    m = CUT.search(name)
    return (
        (name[: m.start()].strip(), m[1][:-1], name[m.start() :])
        if m
        else (name.strip(), "", "")
    )


def ranking_month(m):
    return abs((int(m[:4]) - 2024) * 12 + int(m[4:]) - 9), m


def compact_archive(c, out):
    """先按唯一名称+编号筛候选，同一身份固定选择距离 2024-09 最近的月份，无参数相似度择优。"""
    from .param_data import originals
    from .vault_reader import VAULT_REF, file_rows

    target = originals()
    out.mkdir(exist_ok=True, parents=True)
    months = [json.loads(r[0]) for r in c.execute("select info from months order by m")]
    chosen = {}
    all_codes = set()
    series = set()
    valid_names = set()
    for m, path, fid, j, code, clean, n, price in c.execute(
        """select f.m,f.path,l.f,l.pos,l.code,l.clean,l.name,l.price from lookup l join file f on f.id=l.f"""
    ):
        all_codes.add(code)
        series.add(key(year_series(n)[0]))
        valid_names.add(clean)
        if clean not in target:
            continue
        priority = (ranking_month(m), path, j)
        pair = (clean, code)
        if pair not in chosen or chosen[pair][0] > priority:
            chosen[pair] = (priority, m, path, fid, j, code)
    get = lru_cache(maxsize=96)(lambda i: file_rows(c, i))
    with gzip.open(
        out / "archive.jsonl.gz", "wt", encoding="utf8", compresslevel=6
    ) as o:
        for rank, m, path, fid, j, code in sorted(
            chosen.values(), key=lambda a: (a[3], a[4])
        ):
            rows = get(fid)
            fields, extra = convert(rows[1:], j)
            if not fields.get(0):
                continue
            o.write(
                compact(
                    dict(
                        code=code,
                        month=m,
                        filename=path,
                        col=j + 1,
                        fields=fields,
                        extra=extra,
                    )
                )
                + "\n"
            )
    with writer(out / "历史包月度清单.csv") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "月份",
                "声明文件数",
                "已读文件",
                "空文件",
                "列宽异常",
                "配置列",
                "剔除车系不符",
                "缺名称",
                "缺编号",
                "保留列数",
                "不同名称",
                "命中教师行数（按名称）",
                "文件SHA256",
            ]
        )
        for v in months:
            w.writerow(v.values())
    with writer(out / "历史包身份异常.csv") as f:
        w = csv.writer(f)
        w.writerow(["月份", "文件名", "配置编号", "文件内车型名"])
        for row in c.execute("select * from mismatch order by m,filename,code"):
            w.writerow([safe(x) for x in row])
    dumpjson(
        out / "archive.json",
        dict(
            ref=VAULT_REF,
            months=months,
            names=len(valid_names),
            codes=len(all_codes),
            series=len(series),
            target_candidates=len(chosen),
            features=[r[0] for r in c.execute("SELECT k FROM feature order by k")],
        ),
    )


def archive_directory(c, out):
    """另存全部有效编号最近一次可读参数，保留年月及源列，不用于判断教师匹配。"""
    from .vault_reader import file_rows

    get = lru_cache(maxsize=32)(lambda i: file_rows(c, i))
    latest = {}
    for m, path, fid, j, code in c.execute(
        "select f.m,f.path,l.f,l.pos,l.code from lookup l join file f on f.id=l.f"
    ):
        candidate = (m, path, fid, j)
        if code not in latest or candidate > latest[code]:
            latest[code] = candidate
    with gzip.open(
        out / "archive_all.jsonl.gz", "wt", encoding="utf8", compresslevel=4
    ) as o:
        for code, (m, path, fid, j) in sorted(latest.items(), key=lambda a: a[1]):
            fields, extra = convert(get(fid)[1:], j)
            if not fields.get(0):
                continue
            o.write(
                compact(
                    dict(code=code, month=m, filename=path, col=j + 1, fields=fields)
                )
                + "\n"
            )
