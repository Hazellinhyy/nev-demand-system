"""交叉核对教师工作簿的逐月表与汇总表。"""

import argparse
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from openpyxl import load_workbook

from backend.verification.audit import BOOK, csv_data, read_sheet
from scripts.paths import RECHECKS


def build(out):
    with closing(load_workbook(BOOK, read_only=True, data_only=True)) as w:
        grp = defaultdict(list)
        for row in read_sheet(w.worksheets[0]):
            grp[row[0]].append(row)
        data = []
        for sheet in w.worksheets[1:]:
            r = read_sheet(sheet)
            sales = 0
            for index, row in enumerate(r, 2):
                count = row[3]
                if type(count) is not int or count < 0:
                    raise ValueError(f"{sheet.title} 第 {index} 行销量不是非负整数")
                sales += count
            data.append(
                [
                    sheet.title,
                    len(r),
                    len(grp[sheet.title]),
                    int(r == grp[sheet.title]),
                    sales,
                    sum(not x[2] for x in r),
                    sum(not x[6] for x in r),
                    len(r) - len(set((x[2], x[4]) for x in r)),
                ]
            )
    out.mkdir(exist_ok=True, parents=True)
    (out / "history.csv").write_bytes(
        csv_data(
            [
                [
                    "月份",
                    "月表行数",
                    "汇总表行数",
                    "逐行完全相同(1为是)",
                    "表内合计销量",
                    "车型缺失行",
                    "ID空白行",
                    "同车型厂商超出首行的记录",
                ]
            ]
            + data
        )
    )
    print(len(data), sum(r[1] for r in data), sum(r[3] for r in data), sum(r[5] for r in data))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=RECHECKS / "history")
    build(parser.parse_args().output)
