"""按目录编号、完整名称与在售状态筛选公开快照，生成首次启动的本地输入。"""

import argparse
import gzip
import hashlib
from pathlib import Path

from backend.domain.param_data import load_fixture
from backend.services.history_service import active_pages
from backend.services.spec_service import shape
from backend.domain.teacher_schema import BASE_DIR, compact
from scripts.paths import RECHECKS


def build(directory):
    directory.mkdir(parents=True, exist_ok=True)
    out = directory / "在售配置快照.jsonl.gz"
    tmp = out.with_suffix(".tmp")
    daily = {r["series_id"]: r["observed"] for r in load_fixture("current")}
    seen = set()
    with gzip.open(tmp, "wt", encoding="utf8", compresslevel=4) as fp:
        for pg in active_pages(BASE_DIR):
            sid = pg["series_id"]
            if daily.get(sid, "") >= pg["observed"] or sid in seen:
                continue
            if shape(pg)[4]:
                seen.add(sid)
                fp.write(compact(pg) + "\n")
    tmp.replace(out)
    (directory / "在售配置快照.sha256").write_text(
        hashlib.sha256(out.read_bytes()).hexdigest(), encoding="ascii"
    )
    print(len(seen), out.stat().st_size)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=RECHECKS / "increments")
    build(parser.parse_args().output)
