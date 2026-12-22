"""读取 swoiow/autohome 的公开月份包，只解析内存中的 CSV，不释放归档中的可执行文件。"""

import base64
import collections
import csv
import hashlib
import io
import json
import re
import sqlite3
import tarfile
import zipfile
import zlib

import zstandard

from .param_data import key, read_clean

VAULT_REF = "5d791c2241a1e48f3be9251b913e41e500563f99"
VAULT_SOURCE = "https://github.com/swoiow/autohome/tree/" + VAULT_REF + "/vaults"
YEAR_RE = re.compile(r"(?:19|20)\d{2}款")


def monthfiles(f, member):
    month = member.split("/")[2]
    manifest = json.loads(f.read(member.replace("data.vault", "manifest.json")))
    raw = f.read(member)
    if manifest["source"] != month or manifest["file_stats"]["size_bytes"] != len(raw):
        raise ValueError("月份与文件校验清单不一致")
    data = zlib.decompress(base64.b85decode(raw))
    with zstandard.ZstdDecompressor().stream_reader(data) as stream:
        data = stream.read()
    t = tarfile.open(mode="r:", fileobj=io.BytesIO(data))
    try:
        files = t.getmembers()
    except tarfile.ReadError:
        files = t.members
    details = {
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
    }

    def records():
        for x in files:
            if (
                not x.isfile()
                or not x.name.endswith(".csv")
                or x.offset_data + x.size > len(data)
            ):
                continue
            raw = t.extractfile(x).read()
            path = x.name.removeprefix("./")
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
                    table.get("厂商指导价(元)")
                    or table.get("厂商指导价")
                    or [""] * len(name_row)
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
                    if not model or (
                        YEAR_RE.search(name) and model not in key(path[:-4])
                    ):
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
            info.update(
                unique_names=len(names), teacher_rows=sum(teacher[n] for n in names)
            )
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
    return list(
        csv.reader(io.StringIO(zlib.decompress(b).decode("utf-8-sig"), newline=""))
    )
