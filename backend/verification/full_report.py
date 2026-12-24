"""单文件报告只展示核验结论及清洗后的字段。"""

import argparse
import base64
import csv
import gzip
import json
from pathlib import Path

from ..domain.clean_specs import CLEAN
from ..collection.full_catalog import read
from ..domain.teacher_schema import BASE_DIR, HEAD, ROOT, compact

REPORT_DIR = ROOT / "reports"
REPORT = "00_全目录与历史年款核验.html"


def report(data=BASE_DIR, target=ROOT / "data/rechecks/full" / REPORT):
    chunks = []
    buf = []

    def flush():
        chunks.append(
            base64.b64encode(
                gzip.compress(compact(buf).encode(), compresslevel=4)
            ).decode()
        )
        buf.clear()

    with (data / CLEAN).open(encoding="gb18030", newline="") as fp:
        it = csv.reader(fp)
        if next(it) != HEAD:
            raise ValueError("字段不一致")
        for row in it:
            buf.append([[i, v] for i, v in enumerate(row) if v])
            if len(buf) == 100:
                flush()
    if buf:
        flush()
    facts = json.loads((data / "facts.json").read_text(encoding="utf8"))
    content = compact([facts, read(data / "cases.json.gz"), HEAD, chunks]).replace(
        "<", r"\u003c"
    )
    template = Path(__file__).with_name("full_template.html").read_text(encoding="utf8")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(template.replace("/*DATA*/", content), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "data/rechecks/full")
    report(target=parser.parse_args().output / REPORT)
