"""单独保留汽车之家的网页快照，投影为教师 CSV 的 1689 列。"""

import csv
import io
import json
import os
import re
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

from .autohome import verify
from .oweidata import digest

BASE = Path(__file__).resolve().parents[1]
CSV = Path(os.getenv("SPECS_FILE", BASE / "data/raw/autohome_vehicle_specs.csv"))
FOLDER = BASE / "evidence/autohome"
KEYS = [
    "厂商",
    "级别",
    "能源类型",
    "厂商指导价(元)",
    "上市时间",
    "长*宽*高(mm)",
    "轴距(mm)",
]
EMPTY = {"", "-", "—", "暂无", "暂无报价", "暂无数据", "--"}


def key(v):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(v))).casefold()


def read_clean():
    with CSV.open(encoding="gb18030", newline="") as f:
        yield from csv.reader(f)


HEAD = next(read_clean())


if len(HEAD) != 1689 or len(set(HEAD)) != len(HEAD):
    raise RuntimeError("参数表需要与教师 1689 列原件一致")
HSET = set(HEAD) - {"车型", "经销商报价"}
LABEL_COUNT = Counter(key(k) for k in HSET)
LABELS = {key(k): k for k in HSET if LABEL_COUNT[key(k)] == 1}


@lru_cache(maxsize=1)
def originals():
    index = defaultdict(list)
    rows = read_clean()
    next(rows)
    for line, row in enumerate(rows, 2):
        if len(row) != len(HEAD):
            raise ValueError("原始行宽不一致")
        index[key(row[0])].append((line, {k: v for k, v in zip(HEAD, row) if v}))
    return dict(index)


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


def project(page):
    verify(page)
    rows = page["values"]
    specs = page["specs"]
    if not specs or any(len(r) != len(specs) + 1 for r in rows):
        raise ValueError("配置表行宽错误")
    for j, (spec_id, trim) in enumerate(specs, 1):
        fields = {"车型": page["name"] + " " + trim}
        extra = {}
        if page.get("catalog_source") == "public_series":
            from .teacher_schema import convert

            mapped, extra = convert(rows, j)
            fields.update(
                {HEAD[i]: v for i, v in mapped.items() if i and HEAD[i] != "经销商报价"}
            )
        for raw in [] if page.get("catalog_source") == "public_series" else rows:
            label, v = raw[0], raw[j].strip()
            name = label if label in HSET else LABELS.get(key(label))
            if (
                name is None
                or label in ["外观颜色", "内饰颜色"]
                and re.fullmatch("共\\d+色", v)
            ):
                extra[label] = v
                continue
            # 同一页面常在基本参数与车身两节重复车身结构。原表使用“车身”节的形式。
            v = normalized(name, v)
            if name in fields and fields[name] != v and fields[name] not in EMPTY:
                extra[name + "（重复项）"] = fields[name] if name == "车身结构" else v
                if name != "车身结构" or v in EMPTY:
                    continue
            if v:
                fields[name] = v
        from .clean_specs import consistency
        from .teacher_schema import INDEX

        clean = {INDEX[k]: str(v) for k, v in fields.items() if v not in EMPTY}
        for i, why in consistency(clean):
            fields.pop(HEAD[i], None)
            extra[HEAD[i] + "（未采用）"] = why
        out = dict(
            series_id=page["series_id"],
            spec_id=spec_id,
            source=page["url"],
            at=page["observed"],
            fields=fields,
            extra=extra,
            kind="历史" if page["year"] else "在售",
            fingerprint=digest([page["series_id"], spec_id, fields]),
        )
        yield out


@lru_cache(maxsize=1)
def old_ids():
    with (BASE / "evidence/full/清洗去向.csv").open(
        encoding="utf-8-sig", newline=""
    ) as f:
        return {r["配置编号"] for r in csv.DictReader(f) if r["配置编号"]}


@lru_cache(maxsize=1)
def identity_map():
    with (BASE / "evidence/full/清洗去向.csv").open(
        encoding="utf-8-sig", newline=""
    ) as f:
        return {
            key(r["车型"]): r["配置编号"] if r["处理"] == "纳入主表" else None
            for r in csv.DictReader(f)
            if r["处理"] != "重复编号合并"
        }


def classify(rec):
    """保守匹配完整配置名，厂商与动力作独立核验，不强行套用车系名。"""
    f = rec["fields"]
    name = key(f["车型"])
    base = originals().get(name, [])
    if not name or any(f.get(k, "") in EMPTY for k in ("厂商", "级别", "能源类型")):
        return "字段缺失", None, None
    if name in identity_map() and identity_map()[name] != str(rec.get("spec_id")):
        return "身份冲突", None, None
    if not base:
        if str(rec.get("spec_id")) in old_ids():
            return "身份冲突", None, None
        return "新增候选", None, None
    if len(base) != 1:
        return "主表重名", None, None
    line, old = base[0]
    if any(key(old.get(k, "")) != key(f[k]) for k in ["厂商", "能源类型"]):
        return "身份冲突", line, old
    return "主表同款", line, old


def compare_row(rec):
    status, line, old = classify(rec)
    f = rec["fields"]

    def state(k):
        a = old.get(k, "").strip()
        b = f.get(k, "").strip()
        if a in EMPTY or b in EMPTY:
            return (
                "仅网页有值"
                if b not in EMPTY
                else ("仅主表有值" if a not in EMPTY else "均无有效值")
            )
        return "一致" if key(normalized(k, a)) == key(b) else "不同"

    totals = Counter(state(k) for k in HEAD if k != "车型") if old else {}
    return {
        "name": f["车型"],
        "mode": rec["kind"],
        "series_id": rec["series_id"],
        "spec_id": rec["spec_id"],
        "status": status,
        "line": line,
        "mapped": len(f),
        "useful": sum(v not in EMPTY for v in f.values()),
        "extras": len(rec["extra"]),
        "equal": totals.get("一致", 0),
        "diff": totals.get("不同", 0),
        "old_only": totals.get("仅主表有值", 0),
        "web_only": totals.get("仅网页有值", 0),
        "keys_equal": sum(state(k) == "一致" for k in KEYS) if old else None,
        "keys": [[k, old.get(k, ""), f.get(k, ""), state(k)] for k in KEYS]
        if old
        else [],
        "fields": [
            [k, old.get(k, ""), f.get(k, ""), state(k)]
            for k in HEAD
            if k != "车型" and state(k) != "均无有效值"
        ]
        if old
        else [],
    }


def compatible(records, include_original=False):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\r\n")
    if include_original:
        writer.writerows(read_clean())
    else:
        writer.writerow(HEAD)
    for r in records:
        writer.writerow([safe(r["fields"].get(k, "")) for k in HEAD])
    return stream.getvalue().encode("gb18030")


def load_fixture(name):
    return json.loads((FOLDER / (name + ".json")).read_text(encoding="utf-8"))


def catalog_map(parts):
    result = {}
    for part in parts:
        if not part["rows"]:
            continue
        if digest(part["rows"]) != part.get("sha256"):
            raise ValueError("目录校验失败")
        for row in part["rows"]:
            result[row[0]] = row
    return result
