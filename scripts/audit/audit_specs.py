"""复核主表摘要、字段、编号及初始在售样本。"""

import argparse
import csv
from collections import Counter

from backend.core.files import file_sha256
from backend.verification.audit import load_json
from backend.domain.clean_specs import CLEAN
from backend.core.config import get_specs_file
from backend.domain.param_data import (
    HEAD,
    classify,
    key,
    load_fixture,
    project,
    read_clean,
)
from backend.domain.teacher_schema import BASE_DIR, consistency

if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    facts = load_json(BASE_DIR / "facts.json")["clean"]
    assert file_sha256(get_specs_file()) == file_sha256(BASE_DIR / CLEAN) == facts["sha256"]
    rows = read_clean()
    assert next(rows) == HEAD and len(HEAD) == 1689
    names = set()
    for r in rows:
        assert len(r) == len(HEAD) and key(r[0]) not in names
        assert not consistency({i: v for i, v in enumerate(r) if v})
        names.add(key(r[0]))
    with (BASE_DIR / "清洗去向.csv").open(encoding="utf-8-sig", newline="") as f:
        accepted = [r["配置编号"] for r in csv.DictReader(f) if r["处理"] == "纳入主表"]
    assert len(names) == facts["rows"] == len(accepted) == len(set(accepted))
    print("清洗主表", len(names), len(HEAD))
    print(
        Counter(classify(r)[0] for pg in load_fixture("current") for r in project(pg))
    )
