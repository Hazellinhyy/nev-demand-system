"""读取已保存的公开页面快照，重建核验明细和单文件离线报告。"""

import argparse
import json
from pathlib import Path

from backend.collection.oweidata import save_json
from backend.core.files import file_sha256
from backend.verification.audit import (
    BASEHASH,
    BOOK,
    BUNDLE,
    FIELDS,
    ROOT,
    SITE,
    acceptance,
    check_source,
    compare,
    comparison_csv,
    csv_data,
    load_json,
    match_models,
    stats,
    teacher,
)
from scripts.paths import RECHECKS, add_report_dir, directory_url, report_path


def archive_stats(snap):
    """按原离线报告的字段定义重建存档，避免改变交付证据的字节内容。"""
    info = stats(snap)
    if snap.get("unpublished") and not info["complete"] and not info["error"]:
        # 旧格式此处记录空榜已采集行的合计。模板通过 complete 显示“未纳入”。
        # 在线统计和新抓取的摘要继续返回空值。
        info.update(sales=0, repeated=0)
    return info


def build(dest, report_dir=None):
    assert file_sha256(BOOK) == BASEHASH
    (dest / "live").mkdir(exist_ok=True, parents=True)
    live = {}
    for path in sorted(BUNDLE.glob("20??-??.json")):
        d = load_json(path)
        if d["complete"]:
            check_source(d, path.stem)
            (dest / "live" / (path.stem + ".csv")).write_bytes(csv_data([FIELDS] + d["rows"]))
        live[path.stem] = d
    may, october = live["2026-05"], live["2026-10"]
    gate = acceptance(october, may)
    diff = compare(may["rows"])
    by_car = match_models(may["rows"])
    (dest / "comparison_rank.csv").write_bytes(comparison_csv(diff))
    (dest / "comparison_model.csv").write_bytes(
        csv_data(
            [["原表" + f for f in FIELDS] + ["网页" + f for f in FIELDS] + ["匹配状态"]] + by_car
        )
    )
    moved = sum(r[-1] == "同销量调序" for r in by_car)
    matched = sum(r[-1] == "原排名相同" for r in by_car) + moved
    assert matched == 594 and moved == 8
    total = 0
    for row in teacher():
        sales = row[3]
        if type(sales) is not int or sales < 0:
            raise ValueError(f"五月教师原表第 {row[1]} 名销量不是非负整数")
        total += sales
    assert sum(r[3] for r in may["rows"]) == total == 1522225
    new = [r for k, v in live.items() if k > "2026-05" and v["complete"] for r in v["rows"]]
    (dest / "increment.csv").write_bytes(csv_data([FIELDS] + new))
    page_log = [
        [d["month"], p["page"], p["start"], p["end"], p["at"], p["sha256"], SITE]
        for d in live.values()
        for p in d["pages"]
    ]
    (dest / "pages.csv").write_bytes(
        csv_data(
            [
                [
                    "月份",
                    "页",
                    "起始排名",
                    "末尾排名",
                    "采集时间",
                    "行内容 SHA256",
                    "来源",
                ]
            ]
            + page_log
        )
    )
    meta = dict(
        months=[archive_stats(s) for s in live.values()],
        gate=gate,
        modelMatches=matched,
        ties=moved,
        differences={
            k: sum(r[i] != r[i + 7] for r in diff["details"]) for i, k in enumerate(FIELDS)
        },
        newRows=len(new),
        pageTotal=len(page_log),
        rawSHA256=file_sha256(BOOK),
        specSHA256=file_sha256(BOOK.parent / "autohome_vehicle_specs.csv"),
    )
    save_json(dest / "summary.json", meta)
    meta.update(
        detail=diff["details"],
        models=by_car,
        experiment=load_json(BUNDLE.parent / "benchmark.json"),
    )
    page = (ROOT / "docs/report_template.html").read_text(encoding="utf-8")
    target = report_path(report_dir or dest, "01_实测报告.html")
    page = page.replace("/*ROOT*/", directory_url(target, ROOT))
    page = page.replace("/*REPORTS*/", directory_url(target, ROOT / "reports"))
    target.write_text(
        page.replace("/*DATA*/null", json.dumps(meta, ensure_ascii=False).replace("<", "\\u003c")),
        encoding="utf-8",
    )
    print(meta["gate"], meta["differences"], meta["pageTotal"], len(new))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=RECHECKS / "report")
    add_report_dir(parser)
    args = parser.parse_args()
    build(args.output, args.report_dir)
