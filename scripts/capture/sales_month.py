"""单月公开销量实采与离线复核。独立输出，不接触业务数据库。"""

import argparse
import json
import re
from datetime import datetime
from pathlib import Path

from backend.collection.oweidata import CST, FIELDS, collect, save_json
from backend.collection.sales_package import (
    PACKAGE_SUFFIX,
    pack_snapshot,
    read_package,
    receive_package,
    unpack_snapshot,
)
from backend.verification.audit import csv_data, load_json, verify_snapshot
from scripts.paths import RECHECKS


def capture(month: str, folder: Path) -> dict:
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", month):
        raise ValueError("月份格式应为 YYYY-MM")
    if month >= datetime.now(CST).strftime("%Y-%m"):
        raise ValueError("仅采集北京时间已经结束的月份")
    # 不复用或覆盖任何已有目录。中断时保留最后一份成功解析的分页证据。
    folder.mkdir(parents=True, exist_ok=False)
    path = folder / f"{month}.json"

    def progress(snapshot):
        save_json(path, snapshot)
        print(month, snapshot["step"], len(snapshot["rows"]), flush=True)

    snap = collect(month, progress)
    result = verify_snapshot(snap, month)
    if result["status"] == "verified":
        (folder / f"{month}.csv").write_bytes(csv_data([FIELDS, *snap["rows"]]))
        if month >= "2026-06":
            (folder / f"{month}{PACKAGE_SUFFIX}").write_bytes(pack_snapshot(snap))
    elif snap.get("error"):
        result["message"] = snap["error"]
    save_json(folder / "summary.json", result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("month", help="核对目标月份 YYYY-MM")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true", help="只访问公开榜单，逐页读取该月数据")
    mode.add_argument("--replay", type=Path, help="只读本地 JSON 快照或离线包，不联网")
    mode.add_argument("--pack", type=Path, help="把验证通过的本地 JSON 快照制成离线包")
    parser.add_argument(
        "--output", type=Path, help="实采时指定新目录，打包时指定新的 .nev-sales.json 文件"
    )
    parser.add_argument(
        "--deliver-to", type=Path, help="将通过验证的增量月包原子投递到已接入的目录"
    )
    args = parser.parse_args(argv)
    if args.deliver_to and (args.replay or args.month < "2026-06"):
        parser.error("仅支持在 2026-06 起的 --live 或 --pack 任务中投递")
    if args.deliver_to and (not args.deliver_to.is_dir() or args.deliver_to.is_symlink()):
        parser.error("请先接入可信的月包目录，不支持符号链接")
    try:
        if args.live:
            folder = args.output or RECHECKS / datetime.now(CST).strftime("sales-%Y%m%d-%H%M%S")
            result = capture(args.month, folder)
            print(folder)
        elif args.pack:
            if (not args.output and not args.deliver_to) or (
                args.output and not args.output.name.endswith(PACKAGE_SUFFIX)
            ):
                parser.error("打包时需要 --output 目标文件.nev-sales.json 或 --deliver-to 目录")
            snap = load_json(args.pack)
            if not isinstance(snap, dict) or snap.get("month") != args.month:
                raise ValueError("快照月份与目标月份不符")
            data = pack_snapshot(snap)
            if args.output:
                with args.output.open("xb") as output:
                    output.write(data)
                print(args.output)
            result = verify_snapshot(snap, args.month)
        else:
            if args.output:
                parser.error("离线复核不写文件，请移除 --output")
            snap = (
                unpack_snapshot(read_package(args.replay))
                if args.replay.name.endswith(PACKAGE_SUFFIX)
                else load_json(args.replay)
            )
            if not isinstance(snap, dict):
                raise ValueError("需要销量快照 JSON 对象")
            result = verify_snapshot(snap, args.month)
        if args.deliver_to and result["status"] == "verified":
            if args.live:
                data = read_package(folder / f"{args.month}{PACKAGE_SUFFIX}")
            receipt = receive_package(args.deliver_to, data)
            print("已投递" if receipt["created"] else "已存在", args.deliver_to / receipt["name"])
    except (OSError, ValueError) as exc:
        parser.exit(1, f"实采或复核失败：{exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return {"verified": 0, "unpublished": 2, "failed": 1}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
