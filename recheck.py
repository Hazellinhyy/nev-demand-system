"""从应用目录运行 python recheck.py ，结果仅写入 data/rechecks。"""

import sys
from datetime import datetime
from pathlib import Path

from backend.audit import acceptance, compare, comparison_csv, csv_data, stats
from backend.oweidata import CST, FIELDS, TARGETS, collect, save_json


def run(folder):
    folder.mkdir(exist_ok=True, parents=True)

    def report(snap):
        print(
            snap["month"],
            snap["step"],
            len(snap["rows"]),
            snap.get("error") or "",
            flush=True,
        )
        save_json(folder / (snap["month"] + ".json"), snap)

    snaps = []
    for month in TARGETS:
        snap = collect(month, report)
        snaps.append(snap)
        (folder / (month + ".csv")).write_bytes(csv_data([FIELDS] + snap["rows"]))
        if snap.get("http") in (401, 403, 429) or any(
            r["status"] in (401, 403, 429) for r in snap["requests"]
        ):
            print("站点限制访问，停止本轮采集")
            break
    may = snaps[1] if len(snaps) > 1 else None
    verdict = acceptance(snaps[0], may)
    result = compare(may["rows"] if may else [])
    (folder / "may_comparison.csv").write_bytes(comparison_csv(result))
    save_json(
        folder / "summary.json", dict(months=[stats(s) for s in snaps], verdict=verdict)
    )
    print(folder, verdict)
    return verdict


if __name__ == "__main__":
    verdict = run(
        Path(__file__).resolve().parent
        / "data"
        / "rechecks"
        / datetime.now(CST).strftime("%Y%m%d-%H%M%S")
    )
    sys.exit(0 if verdict["exact_pass"] else (2 if verdict["passed"] else 1))
