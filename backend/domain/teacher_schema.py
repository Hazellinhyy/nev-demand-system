"""基准列、历史包和原站页面的保守字段映射。所有扩展 CSV 列均由教师表首行定义。"""

import csv
import gzip
import html
import json
import re
import unicodedata
from collections import Counter
from functools import lru_cache

from ..core.config import ROOT, get_specs_file

BASE_DIR = ROOT / "evidence/full"
ORIGINAL_SHA = "371cc4a048b0aa6d8a0b92b5f9a5ffd311b15cb8e5ccfb2f43418a85010476f1"

EMPTY = {"", "-", "—", "暂无", "暂无报价", "暂无数据", "--"}


def key(v):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(v))).casefold()


def read_clean():
    with get_specs_file().open(encoding="gb18030", newline="") as f:
        yield from csv.reader(f)


HEAD = next(read_clean())


if len(HEAD) != 1689 or len(set(HEAD)) != len(HEAD):
    raise RuntimeError("参数表需要与教师 1689 列原件一致")


def normalized(k, v):
    s = str(v).strip()
    if k == "上市时间":
        m = re.fullmatch(r"(20\d\d)[./-](\d{1,2})(?:[./-]\d{1,2})?", s)
        if m:
            return f"{m[1]}.{int(m[2]):02d}"
    return re.sub(r"\s*去选装\s*$", "", s)


def safe(v):
    # 网页来源单元格不作为表格公式执行。
    return (
        "'" + v
        if v.lstrip().startswith(("=", "+", "@", "-"))
        and v != "-"
        and not re.fullmatch(r"-\d+(\.\d+)?", v)
        else v
    )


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
