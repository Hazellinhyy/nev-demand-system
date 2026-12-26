"""锁定 10 月版样本及三步预测。仅在三个目标月均有可信月包后计分，不调用联网或发布接口。"""

from __future__ import annotations

import argparse
import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from multiprocessing import get_context
from pathlib import Path

import pandas as pd

from backend.collection.oweidata import CST
from backend.collection.sales_package import read_package, unpack_snapshot
from backend.core.config import ROOT
from backend.domain.history_clean import check_unique, clean_month
from backend.domain.may_reconcile import boundary_duplicates
from backend.repositories.experiment_repository import snapshot_digest
from scripts.audit import rolling_study as study
from scripts.paths import RECHECKS
from scripts.snapshot import isolated_snapshot

ORIGIN = "2026-10"
MONTHS = study.targets(ORIGIN)
ARCHIVE = ROOT / "docs" / "验收样例" / "十月版待核对预测.json"
SHA256 = "e24cb5621d9a506882460aea2cc081e2904376f6d83b669fb7c8e72716b6f185"


def cohort():
    from backend.services import market_service as market

    with isolated_snapshot("extended"):
        snap = market.current_snapshot()
        if not market.is_using_teacher() or snap.cutoff.strftime("%Y-%m") != ORIGIN:
            raise ValueError("须使用随包的 2026 年 10 月扩展快照")
        rows, excluded = study.sample(market.filtered_sales("新能源汽车", snap), ORIGIN)
        return snap.metadata(), excluded, rows


def freeze(path, workers):
    from backend.domain.forecasting.registry import compare_parameters
    from backend.services.algorithm_catalog import library_versions

    if path.exists():
        raise FileExistsError("输出文件已存在，拒绝覆盖先前的预测")
    meta, excluded, rows = cohort()
    print("入组", len(rows), "个车系，训练截止", ORIGIN, flush=True)
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
        forecasts = [part[0] for part in pool.map(study.fit_vehicle, ([r] for r in rows))]
    frozen = dict(
        created_at=datetime.now(CST).isoformat(timespec="seconds"),
        origin=ORIGIN,
        months=MONTHS,
        version=meta,
        rejected=excluded,
        libraries=library_versions(),
        parameters=compare_parameters(),
        rule="与九期实验相同。三个目标月份均按车系与厂商唯一匹配，五种方法共同配对后比较 MAE。",
        records=forecasts,
    )
    write_new(path, frozen)
    print(path, hashlib.sha256(path.read_bytes()).hexdigest())


def write_new(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(content, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def archive():
    data = ARCHIVE.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("预测文件与已封存摘要不一致")
    frozen = json.loads(data)
    if frozen["origin"] != ORIGIN or frozen["months"] != MONTHS:
        raise ValueError("预测起点或目标月份已发生变化")
    return frozen


def verify():
    frozen = archive()
    version, excluded, cohort_rows = cohort()
    if version != frozen["version"] or excluded != frozen["rejected"]:
        raise ValueError("版本或排除记录不符")
    for row, forecast in zip(cohort_rows, frozen["records"], strict=True):
        if forecast["input_digest"] != snapshot_digest(row) or any(
            forecast[k] != row[k] for k in ("vehicle", "maker", "origin")
        ):
            raise ValueError("车系或训练输入摘要不符")
        if "actual" in forecast or "status" in forecast:
            raise ValueError("封存文件不能包含后到实绩或评分")
    return dict(
        origin=ORIGIN, months=MONTHS, eligible=len(cohort_rows), rejected=excluded, sha256=SHA256
    )


def score_packages(paths):
    frozen = archive()
    sources = {}
    observations = []
    for path in paths:
        data = read_package(path)
        snap = unpack_snapshot(data)
        month = snap["month"]
        if month not in MONTHS or month in sources:
            raise ValueError("只可提供不同的目标月整月包")
        if month >= datetime.now(CST).strftime("%Y-%m"):
            raise ValueError("不接收尚未结束的月份")
        if boundary_duplicates(snap):
            raise ValueError("发现跨页重复，需重新核验")
        check_unique(snap["rows"])
        sources[month] = dict(
            rows_sha256=snap["sha256"], package_sha256=hashlib.sha256(data).hexdigest()
        )
        for r in clean_month(snap["rows"]):
            observations.append((pd.Timestamp(month + "-01"), r[2], r[4], int(r[3])))
    pending = [m for m in MONTHS if m not in sources]
    result = dict(
        archive_sha256=SHA256,
        origin=ORIGIN,
        months=MONTHS,
        sources=sources,
        pending=pending,
        summary=None,
    )
    if pending:
        return result
    frame = pd.DataFrame.from_records(observations, columns=["month", "vehicle", "maker", "sales"])
    records = study.score(frame, frozen["records"])
    return {**result, "records": records, "summary": study.summarize(records)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--freeze", type=Path, help="用同版样本重训，写到新文件。评分始终使用原封存文件"
    )
    mode.add_argument("--verify", action="store_true", help="复建入组名单并核验完整训练序列")
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    parser.add_argument("--output", type=Path, default=RECHECKS / "forward_scores.json")
    parser.add_argument(
        "packages", type=Path, nargs="*", help="三个目标月的 .nev-sales.json 文件，可分批检查"
    )
    args = parser.parse_args()
    if args.packages and (args.freeze or args.verify):
        parser.error("冻结或验档时不得提供实绩")
    if args.freeze:
        freeze(args.freeze, args.workers)
    elif args.verify:
        print(verify())
    else:
        result = score_packages(args.packages)
        if result["pending"]:
            print("未齐，不计分。等待月份", *result["pending"])
        else:
            if args.output.exists():
                parser.error("请更换输出文件，保留每次复核记录")
            write_new(args.output, result)
            print(args.output, result["summary"])


if __name__ == "__main__":
    main()
