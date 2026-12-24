"""重新采集鸥维月榜，核验 10 月及 5 月数据。"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

from backend.verification.audit import acceptance, compare, comparison_csv, csv_data, stats
from scripts.paths import RECHECKS
from backend.collection.oweidata import CST, FIELDS, TARGETS, collect, save_json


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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=RECHECKS / datetime.now(CST).strftime("%Y%m%d-%H%M%S")
    )
    verdict = run(parser.parse_args().output)
    sys.exit(0 if verdict["exact_pass"] else (2 if verdict["passed"] else 1))
