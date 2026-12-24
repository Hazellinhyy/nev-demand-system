"""用项目内原始文件重建五月的差异清单、修订表和可离线查看的逐行证据。"""

import argparse
import base64
from pathlib import Path
import json
from collections import Counter
from openpyxl import load_workbook
from scripts.paths import RECHECKS, add_report_dir, report_path
from backend.verification.audit import (
    BOOK,
    BUNDLE,
    FIELDS,
    ROOT,
    check_source,
    csv_data,
    history_rows,
    load_json,
    read_sheet,
    teacher,
)
from backend.domain.may_reconcile import (
    APR,
    MAY,
    EVIDENCE,
    ALIASES,
    independent,
    certificate,
    pair,
    repair_history,
    boundary_duplicates,
)

TITLE = "2026年5月销量_84条差异核验"
KINDS = ["仅售价", "车型或厂商", "同销量调序", "重复与缺项"]


def bypair(rows, row):
    return [item for item in rows if pair(item) == pair(row)]


def records():
    a, m = [load_json(EVIDENCE / (period + "_独立复采.json")) for period in (APR, MAY)]
    aweb, web = independent(a), independent(m)
    xls = load_workbook(BOOK, read_only=True, data_only=True)
    try:
        april = read_sheet(xls[APR])
    finally:
        xls.close()
    july = load_json(BUNDLE / "2026-07.json")
    check_source(july, "2026-07")
    june = load_json(BUNDLE / "2026-06.json")
    check_source(june, "2026-06")
    original = teacher()
    revised, moves = certificate()
    history = history_rows()
    if [x for x in history if x[0] == APR] != april:
        raise ValueError("四月工作表不一致")
    checked = repair_history(history)
    assert sum(x != y for x, y in zip(history, checked)) == 23
    assert len(april) == len(aweb) == 614 and all(
        x[3] == y[3] for x, y in zip(april, aweb)
    )
    assert not boundary_duplicates(m)
    output = []
    for old, new, final in zip(original, web, revised):
        if old == new:
            continue
        rank = old[1]
        diffs = [label for label, x, y in zip(FIELDS, old, new) if x != y]
        pg = m["pages"][(rank - 1) // m["page_size"]]
        row = dict(
            rank=rank,
            old=old,
            new=new,
            final=final,
            fields="、".join(diffs),
            page=pg["page"],
            time=pg["at"],
            dest=rank,
            source=rank,
        )
        if rank >= 601:
            row["source"] = next((k for k, v in moves.items() if v == rank), None)
            row["dest"] = moves.get(rank)
            if rank in moves:
                row["kind"] = KINDS[2]
                row["basis"] = (
                    f"{old[2]}在网页第 {moves[rank]} 名。除排名外其余六列完全相同。"
                )
                row["action"] = (
                    f"原车移至第 {moves[rank]} 名。第 {rank} 名按网页记为{new[2]}。"
                )
                assert old[2:] == web[moves[rank] - 1][2:]
            else:
                row["kind"] = KINDS[3]
                row["basis"] = (
                    "教师第 600、603 名除排名外相同。网页第 600 名保留大众ID.7 VIZZION，第 607 名有比亚迪e2。第 603 名是原表第 606 名星纪元 ET。"
                )
                row["action"] = (
                    "在 1 辆并列组内删去第二条 ID.7，按网页补入比亚迪e2。不能把原表第 603 名直接改名为 e2。"
                )
            row["price"] = False
        else:
            before = bypair(april, old)
            april_online = bypair(aweb, old)
            after = bypair(june["rows"], new) or bypair(july["rows"], new)
            assert len(after) == 1 and (after[0][0] == "2026-07") == (rank == 459)
            row["apr"] = before
            row["apr_web"] = april_online
            row["jun"] = after
            row["price"] = old[5] != new[5]
            if row["price"]:
                assert (not before or all(x[5] == old[5] for x in before)) and after[0][
                    5
                ] == new[5]
            if pair(old) != pair(new):
                assert ALIASES[pair(old)] == pair(new)
                assert (
                    len(before) == 1
                    and before == april_online
                    and not bypair(original, new)
                    and not bypair(web, old)
                )
                row["kind"] = KINDS[1]
                row["basis"] = (
                    f"4 月两份榜单第 {before[0][1]} 名沿用原写法，6 月网页第 {after[0][1]} 名采用新写法。5 月同排名同销量，按车系与厂商组合建立对照。"
                )
                row["action"] = (
                    "按网页统一车型或厂商标记，销量不动。暂不据此推定企业更名或不同动力版本等同。"
                )
                if row["price"]:
                    row["action"] += "保留原报价，另列网页价。"
                if rank == 352:
                    row["action"] = (
                        "按极狐问道V9归类。原价为零区间占位，界面按暂无报价处理，网页价另列。"
                    )
            else:
                row["kind"] = KINDS[0]
                row["basis"] = (
                    (
                        "原表与教师 4 月同车同价，"
                        if before
                        else "教师 4 月表未找到相同车型与厂商，"
                    )
                    + f"网页与 {int(after[0][0][-2:])} 月同车同价。无法据此确定 5 月实际成交价。"
                )
                row["action"] = "沿用教师的历史报价，网页报价另存。价格不作为预测输入。"
            if rank == 164:
                row["basis"] += "4 月网页的熊猫报价本身也与教师 4 月表有差别。"
            if rank == 475:
                row["basis"] += (
                    "4 月网页该车跨页出现两次，价格均为零占位，不用它修订 5 月。"
                )
        output.append(row)
    assert Counter(d["kind"] for d in output) == dict(zip(KINDS, (61, 14, 8, 1)))
    clean = [r for r in output if r["price"]]
    assert len(clean) == 68 and sum(bool(r["apr"]) for r in clean) == 65
    assert sum(any(x[5] == r["old"][5] for x in r["apr_web"]) for r in clean) == 63
    assert sum(list(x) == y for x, y in zip(revised, web)) == 541
    assert sum(x == y for x, y in zip(original, web)) == 525
    return output, revised


def make_csv(rows):
    head = [
        "原排名",
        "类别",
        "原始差异字段",
        "教师原车修订后排名",
        "修订位置对应的教师排名",
        "判定依据",
        "处理方式",
        "复采网页页码",
        "复采时间",
    ]
    head += [
        source + label
        for source in ("教师原表 · ", "同排名网页 · ", "同排名修订表 · ")
        for label in FIELDS
    ]
    head += [
        "教师4月相同车系及厂商价格",
        "网页4月相同车系及厂商价格",
        "网页后续首个对照月报价",
    ]
    data = []
    for r in rows:
        line = [
            r["rank"],
            r["kind"],
            r["fields"],
            r["dest"] or "重复项去除",
            r["source"] or "据网页补入",
            r["basis"],
            r["action"],
            r["page"],
            r["time"],
        ]
        for k in ("old", "new", "final"):
            line.extend(r[k])
        for k in ("apr", "apr_web", "jun"):
            line.append(
                " / ".join(x[0] + "　" + x[5] for x in r.get(k, []))
                or ("未找到" if k in r else "不适用")
            )
        data.append(line)
    return csv_data([head, *data])


def build(out, report_dir=None):
    out.mkdir(parents=True, exist_ok=True)
    rows, revised = records()
    report = make_csv(rows)
    release = csv_data([FIELDS, *revised])
    (out / "五月84条逐行核验.csv").write_bytes(report)
    (out / "2026-05_修订.csv").write_bytes(release)
    data = dict(
        rows=rows,
        downloads=[base64.b64encode(d).decode("ascii") for d in (report, release)],
    )
    template = (ROOT / "docs/may_template.html").read_text(encoding="utf8")
    page = template.replace(
        "/*MAY*/null",
        json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace(
            "<", r"\u003c"
        ),
    )
    report_path(report_dir or out, TITLE + ".html").write_text(page, encoding="utf8")
    print(
        "原始一致 525，价格 61，名称 14，并列调序 8，重复与缺项 1。修订后同排名七列相同 541。"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=RECHECKS / "may")
    add_report_dir(parser)
    args = parser.parse_args()
    build(args.output, args.report_dir)
