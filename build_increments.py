"""按目录编号、完整名称与在售状态筛选公开快照，生成首次启动的本地输入。"""

from backend import main
from backend import full_api as full, spec_center as sc
from backend.teacher_schema import BASE_DIR, compact
import gzip
from pathlib import Path
import hashlib


def build():
    out = BASE_DIR / "在售配置快照.jsonl.gz"
    tmp = out.with_suffix(".tmp")
    daily = {r["series_id"]: r["observed"] for r in sc.load_fixture("current")}
    seen = set()
    with gzip.open(tmp, "wt", encoding="utf8", compresslevel=4) as fp:
        for pg in full.active_pages(BASE_DIR):
            sid = pg["series_id"]
            if daily.get(sid, "") >= pg["observed"] or sid in seen:
                continue
            if sc.shape(pg)[4]:
                seen.add(sid)
                fp.write(compact(pg) + "\n")
    tmp.replace(out)
    (BASE_DIR / "在售配置快照.sha256").write_text(
        hashlib.sha256(out.read_bytes()).hexdigest(), encoding="ascii"
    )
    print(len(seen), out.stat().st_size)


if __name__ == "__main__":
    build()
