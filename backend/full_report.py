"""单文件报告只展示核验结论及清洗后的字段。"""

import base64
import csv
import gzip
import json
from pathlib import Path

from .clean_specs import CLEAN
from .full_catalog import read
from .teacher_schema import BASE_DIR, HEAD, ROOT, compact

REPORT = "00_全目录与历史年款核验.html"


def report(data=BASE_DIR, target=ROOT / REPORT):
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
    target.write_text(template.replace("/*DATA*/", content), encoding="utf8")


if __name__ == "__main__":
    report()
