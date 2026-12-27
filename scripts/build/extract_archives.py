"""抽取跟核验任务有关的公开档案。只保留目标销量的明细和逐月销量向量。"""

import argparse
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from openpyxl import load_workbook

from backend.collection.oweidata import digest
from backend.verification.audit import ROOT
from scripts.capture.capture_history import targets

BLUE = "eacac939fe85fd8913755ff4cc61f2e0b77f6187"
VAN = "0281fddd7f0a8c17d79c5fe4cbba8711881dfcd6"


def source(f, repo, path, blob):
    b = f.read_bytes()
    if hashlib.sha1(b"blob " + str(len(b)).encode() + b"\0" + b).hexdigest() != blob:
        raise ValueError(f"{path} 与本次使用的 Git 文件版本不同，请另存后重新分析")
    return dict(repository=repo, path=path, blob=blob, sha256=hashlib.sha256(b).hexdigest())


def _integer(value: object, field: str) -> int:
    if type(value) is int or isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdecimal():
        return int(value)
    raise ValueError(f"Sheet1 {field}不是整数：{value!r}")


def extract(blue, van, dest):
    sources = [
        source(
            blue,
            "Blue-CatBlues/powerBi-car-analysis",
            "中国汽车分车型每月销售量.xlsx",
            BLUE,
        ),
        source(van, "vannissiuu/car-sales-tracker", "data/sales.csv", VAN),
    ]
    tasks = targets()
    rows = defaultdict(list)
    high = []
    book = load_workbook(blue, read_only=True, data_only=True)
    try:
        stream = book["Sheet1"].values
        if tuple(next(stream))[:6] != ("年份", "月份", "排名", "车型", "厂商", "销量"):
            raise ValueError("Sheet1 格式有变")
        for y, mo, rank, car, maker, n, price in stream:
            if not y:
                continue
            month = f"{int(str(y).strip('年')):04}-{int(str(mo).strip('月')):02}"
            if month >= "2017" and month not in tasks:
                continue
            sales = _integer(n, "销量")
            if month < "2017" and sales >= 100000:
                high.append([month, car, sales])
            if month in tasks:
                rows[month].append([_integer(rank, "排名"), car, maker, sales, price])
    finally:
        book.close()
    with van.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            month = f"{int(r['year']):04}-{int(r['month']):02}"
            if month in tasks:
                rows[month].append(
                    [
                        len(rows[month]) + 1,
                        r["model"],
                        r["manufacturer"],
                        int(r["sales"]),
                        "",
                    ]
                )
    result = {}
    for month, items in sorted(rows.items()):
        if month < "2024":
            items.sort()
            if [x[0] for x in items] != list(range(1, len(items) + 1)):
                raise ValueError(month)
        result[month] = {
            "archive": int(month >= "2024"),
            "sales": [x[3] for x in items],
            "rows": [r for r in items if r[3] in tasks[month].values()],
        }
    if set(tasks) - set(result) != {"2023-11"}:
        raise ValueError("覆盖范围与预期不同")
    value: dict[str, object] = dict(
        high=sorted(high),
        sources=sources,
        columns=["分月行号", "车型", "厂商", "销量", "报价"],
        months=result,
    )
    value["sha256"] = digest(value)
    dest.parent.mkdir(exist_ok=True, parents=True)
    dest.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf8")
    print(len(result), dest)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("blue", type=Path)
    p.add_argument("van", type=Path)
    p.add_argument("--output", type=Path, default=ROOT / "data/rechecks/archive.json")
    args = p.parse_args()
    extract(args.blue, args.van, args.output)
