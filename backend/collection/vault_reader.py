"""读取 swoiow/autohome 的公开月份包，只解析内存中的 CSV，不释放归档中的可执行文件。"""

import base64
import collections
import csv
import gzip
import hashlib
import io
import json
import re
import sqlite3
import tarfile
import zipfile
import zlib
from functools import lru_cache
from typing import TypedDict

import zstandard

from ..domain.param_data import originals
from ..domain.teacher_schema import (
    compact,
    convert,
    dumpjson,
    key,
    read_clean,
    safe,
    writer,
    year_series,
)

VAULT_REF = "5d791c2241a1e48f3be9251b913e41e500563f99"
VAULT_SOURCE = "https://github.com/swoiow/autohome/tree/" + VAULT_REF + "/vaults"
YEAR_RE = re.compile(r"(?:19|20)\d{2}款")


class _MonthDetails(TypedDict):
    month: str
    declared: int
    sha256: str
    read: int
    empty: int
    shape_error: int
    raw_columns: int
    accepted: int
    wrong_series: int
    no_name: int
    no_spec: int
    unique_names: int
    teacher_rows: int


def _csv_members(data: bytes):
    with tarfile.open(mode="r:", fileobj=io.BytesIO(data)) as archive:
        while True:
            try:
                item = archive.next()
            except tarfile.ReadError:
                # 部分旧月包的尾部不完整，保留此前已完整读取的 CSV。
                break
            if item is None:
                break
            if not item.isfile() or not item.name.endswith(".csv"):
                continue
            if item.offset_data + item.size > len(data):
                continue
            member = archive.extractfile(item)
            if member is not None:
                with member:
                    yield item.name.removeprefix("./"), member.read()


def monthfiles(f, member):
    month = member.split("/")[2]
    manifest = json.loads(f.read(member.replace("data.vault", "manifest.json")))
    raw = f.read(member)
    if manifest["source"] != month or manifest["file_stats"]["size_bytes"] != len(raw):
        raise ValueError("月份与文件校验清单不一致")
    data = zlib.decompress(base64.b85decode(raw))
    with zstandard.ZstdDecompressor().stream_reader(data) as stream:
        data = stream.read()
    details: _MonthDetails = {
        "month": month,
        "declared": manifest["file_stats"]["csv_count"],
        "sha256": hashlib.sha256(raw).hexdigest(),
        "read": 0,
        "empty": 0,
        "shape_error": 0,
        "raw_columns": 0,
        "accepted": 0,
        "wrong_series": 0,
        "no_name": 0,
        "no_spec": 0,
        "unique_names": 0,
        "teacher_rows": 0,
    }

    def records():
        for path, raw in _csv_members(data):
            lines = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline="")))
            details["read"] += 1
            if not lines or len(lines[0]) < 2:
                details["empty"] += 1
                continue
            if any(len(row) != len(lines[0]) for row in lines):
                details["shape_error"] += 1
                continue
            details["raw_columns"] += len(lines[0]) - 1
            yield path, raw, lines

    return details, records()


def create_index(rawfile, dbfile):
    c = sqlite3.connect(dbfile)
    c.executescript("""CREATE TABLE file(id INTEGER PRIMARY KEY,m TEXT,path TEXT,body BLOB);
       CREATE TABLE lookup(f INTEGER,pos INTEGER,code TEXT,clean TEXT,name TEXT,price TEXT);
       CREATE TABLE months(m TEXT PRIMARY KEY,info TEXT);
       CREATE TABLE mismatch(m TEXT,filename TEXT,code TEXT,content TEXT);
       CREATE TABLE feature(k TEXT PRIMARY KEY);""")
    raw = read_clean()
    next(raw)
    teacher = collections.Counter(key(r[0]) for r in raw)
    fields = set()
    with zipfile.ZipFile(rawfile) as z:
        for fn in sorted(z.namelist(), reverse=True):
            if not fn.endswith("/data.vault"):
                continue
            info, items = monthfiles(z, fn)
            m = info["month"]
            names = set()
            for path, data, rows in items:
                table = {r[0]: r for r in rows[1:]}
                fields.update(table.keys())
                name_row = table.get("车型名称") or table.get("车型")
                if not name_row:
                    info["no_name"] += len(rows[0]) - 1
                    continue
                prices = (
                    table.get("厂商指导价(元)") or table.get("厂商指导价") or [""] * len(name_row)
                )
                candidates = []
                for i in range(1, len(name_row)):
                    name = name_row[i].strip()
                    spec = rows[0][i].strip()
                    if not re.fullmatch(r"[1-9][0-9]{0,7}", spec):
                        info["no_spec"] += 1
                        continue
                    if not name or name == "-" or "<span" in name:
                        info["no_name"] += 1
                        continue
                    model = key(YEAR_RE.split(name)[0])
                    # 单列年款缺车系名、表内车系与文件名不符的，均不从文件名猜车款。
                    if not model or (YEAR_RE.search(name) and model not in key(path[:-4])):
                        c.execute(
                            "INSERT INTO mismatch VALUES(?,?,?,?)",
                            (m, path, spec, name),
                        )
                        info["wrong_series"] += 1
                        continue
                    clean = key(name)
                    candidates.append((i, spec, clean, name, prices[i]))
                    names.add(clean)
                if candidates:
                    ident = c.execute(
                        "INSERT INTO file(m,path,body) VALUES(?,?,?)",
                        (m, path, zlib.compress(data, 2)),
                    ).lastrowid
                    c.executemany(
                        "INSERT INTO lookup VALUES(?,?,?,?,?,?)",
                        ((ident, *a) for a in candidates),
                    )
                    info["accepted"] += len(candidates)
            info.update(unique_names=len(names), teacher_rows=sum(teacher[n] for n in names))
            c.execute(
                "INSERT INTO months VALUES(?,?)",
                (m, json.dumps(info, ensure_ascii=False)),
            )
            c.commit()
            print(
                m,
                info["read"],
                info["declared"],
                info["accepted"],
                info["wrong_series"],
                info["teacher_rows"],
                flush=True,
            )
        c.executemany("INSERT INTO feature VALUES(?)", [(k,) for k in sorted(fields)])
        c.executescript(
            "CREATE INDEX by_name ON lookup(clean);CREATE INDEX by_spec ON lookup(code);"
        )
        c.commit()
    c.close()


def file_rows(c, file_id):
    b = c.execute("SELECT body FROM file WHERE id=?", (file_id,)).fetchone()[0]
    return list(csv.reader(io.StringIO(zlib.decompress(b).decode("utf-8-sig"), newline="")))


def ranking_month(m):
    return abs((int(m[:4]) - 2024) * 12 + int(m[4:]) - 9), m


def compact_archive(c, out):
    """先按唯一名称+编号筛候选，同一身份固定选择距离 2024-09 最近的月份，无参数相似度择优。"""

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
    with gzip.open(out / "archive.jsonl.gz", "wt", encoding="utf8", compresslevel=6) as o:
        for rank, m, path, fid, j, code in sorted(chosen.values(), key=lambda a: (a[3], a[4])):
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

    get = lru_cache(maxsize=32)(lambda i: file_rows(c, i))
    latest = {}
    for m, path, fid, j, code in c.execute(
        "select f.m,f.path,l.f,l.pos,l.code from lookup l join file f on f.id=l.f"
    ):
        candidate = (m, path, fid, j)
        if code not in latest or candidate > latest[code]:
            latest[code] = candidate
    with gzip.open(out / "archive_all.jsonl.gz", "wt", encoding="utf8", compresslevel=4) as o:
        for code, (m, path, fid, j) in sorted(latest.items(), key=lambda a: a[1]):
            fields, extra = convert(get(fid)[1:], j)
            if not fields.get(0):
                continue
            o.write(
                compact(dict(code=code, month=m, filename=path, col=j + 1, fields=fields)) + "\n"
            )
