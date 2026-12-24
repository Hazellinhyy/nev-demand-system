"""只读复测，不改变系统审核记录和随包快照。"""

import argparse
from datetime import datetime

from backend.collection.autohome import Restricted, catalogue, fetch, session
from backend.collection.oweidata import CST, save_json
from backend.domain.param_data import BASE, compare_row, compatible, project


def main():
    parser = argparse.ArgumentParser(
        description="复测汽车之家在售配置，默认 Model Y 与星愿"
    )
    parser.add_argument("series", nargs="*", default=["5769", "7806"])
    parser.add_argument("--catalog", action="store_true", help="仅复查 A 至 Z 车系目录")
    args = parser.parse_args()
    root = (
        BASE / "data/rechecks" / datetime.now(CST).strftime("autohome_%Y%m%d_%H%M%S_%f")
    )
    root.mkdir(parents=True)
    print(root, flush=True)
    if not 1 <= len(args.series) <= 50:
        parser.error("每批请指定 1 至 50 个车系")
    with session() as page:
        if args.catalog:
            parts = catalogue(page, lambda p: save_json(root / "catalogue.json", p))
            return int(any(not p["rows"] for p in parts))
        records = []
        errors = {}
        consecutive = 0
        for sid in dict.fromkeys(args.series):
            try:
                data = fetch(page, sid)
                items = list(project(data))
                save_json(root / (sid + ".json"), data)
                records.extend(items)
                consecutive = 0
                print(data["name"], len(items), "款", flush=True)
            except Exception as exc:
                consecutive += 1
                errors[sid] = str(exc)[:300]
                print(sid, errors[sid], flush=True)
                if isinstance(exc, Restricted) or consecutive >= 3:
                    break
        save_json(
            root / "checks.json",
            dict(errors=errors, items=[compare_row(i) for i in records]),
        )
        if records:
            (root / "汽车之家_在售配置.csv").write_bytes(compatible(records))
        return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
