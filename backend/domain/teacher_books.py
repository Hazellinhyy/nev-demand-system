"""只读解析教师模板。训练观测、教师预测、原始行号与网页凭据分开保存。"""

from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from math import isfinite
from zipfile import ZipFile
import re

from openpyxl import load_workbook

CAR = ("预测结果", "精度评价", "文本与来源", "方法与参数", "原始销量")
BAT = ("表1_动力电池装车量", "表2_市场规模", "表3_车辆类型结构", "表4_平均容量完整版")
MAKERS = {
    "宏光MINIEV": "上汽通用五菱",
    "长安Lumin": "长安汽车",
    "零跑C11": "零跑汽车",
    "坦克500新能源": "长城汽车",
}
LABELS = {"rolling": "教师两阶段销量", "battery": "教师电池月报"}


def month_at(m: str, delta: int) -> str:
    y, k = map(int, m.split("-"))
    d = (k - 1) + delta
    return f"{y + d // 12:04d}-{1 + d % 12:02d}"


def numeric(value: object, optional: bool = False) -> float | int | None:
    if value is None and optional:
        return None
    if type(value) not in (float, int) or not isfinite(value) or abs(value) > 1e10:
        raise ValueError("数值缺失、公式未计算或格式异常")
    return value


def records(rows: list[tuple]) -> list[tuple[int, tuple]]:
    return [(i, r) for i, r in enumerate(rows[4:], 5) if r[0] is not None]


def monthly(rows: list[tuple]) -> list[tuple[int, tuple]]:
    out = records(rows)
    if not out or len(out) > 180:
        raise ValueError("月份数量不合法")
    for j, (i, r) in enumerate(out):
        if not re.fullmatch(r"20\d\d-(?:0[1-9]|1[0-2])", str(r[0])) or r[0] != month_at(
            out[0][1][0], j
        ):
            raise ValueError(f"第 {i} 行日期不连续或重复")
    return out


def _car(sheets: dict[str, list[tuple]]) -> dict:
    pred, accuracy, sources, methods, actual = (sheets[k] for k in CAR)
    vehicle = str(pred[0][0]).split("｜")[0].strip()
    if vehicle not in MAKERS or any(
        str(sheets[k][0][0]).split("｜")[0].strip() != vehicle for k in CAR
    ):
        raise ValueError("五张表的车系需一致，支持四个教师样例车系")
    if (
        pred[3][0] != "月份"
        or actual[3][0] != "月份"
        or "实际销量" not in str(pred[3][2])
    ):
        raise ValueError("销量模板列名与第 4 行表头不匹配")
    if (
        pred[3][3:6]
        != ("阶段1预测（辆）", "阶段2历史+文本预测（辆）", "回测是否可评价")
        or sources[3][:3] != ("特征/来源类型", "时间", "数值")
        or actual[3][1] != "用户工作簿销量"
    ):
        raise ValueError("两阶段销量、外部特征或原始销量表头不符")
    raw = {r[0]: (numeric(r[1]), i, r[4]) for i, r in monthly(actual)}
    data = []
    for j, (i, r) in enumerate(monthly(pred)):
        sales = numeric(r[2], True)
        if j < len(raw):
            if (
                r[0] not in raw
                or sales is None
                or sales < 0
                or int(sales) != sales
                or raw[r[0]][0] != sales
                or r[1] != "历史实际"
            ):
                raise ValueError(f"{r[0]} 实绩与原始销量冲突")
        elif r[1] != "未来预测" or sales is not None or r[5] == "是":
            raise ValueError(f"{r[0]} 未来预测区混入实绩")
        if r[5] != ("是" if 18 <= j < len(raw) else "否"):
            raise ValueError(f"{r[0]} 评价标记不符合初始 18 月训练窗")
        data.append(
            dict(
                month=r[0],
                row=i,
                actual=sales,
                one=numeric(r[3]),
                two=numeric(r[4]),
                evaluate=r[5] == "是",
                source=r[7],
                raw_row=raw.get(r[0], (None, None))[1],
                signals=[numeric(x, True) for x in r[8:12]],
                models=list(r[12:14]),
                note=r[14],
            )
        )
    if not (len(raw) >= 24 and 1 <= len(data) - len(raw) <= 12):
        raise ValueError("至少需要24个月实绩和1至12个月独立预测")
    scores = []
    for k, name in enumerate(("旧基准", "教师阶段一", "教师阶段二"), 2):
        item = {str(r[0]): numeric(r[k]) for r in accuracy[4:11]}
        if set(item) != {
            "MAE",
            "RMSE",
            "sMAPE",
            "WAPE",
            "MASE_seasonal",
            "ME_Bias",
            "composite",
        }:
            raise ValueError("精度评价应包含七项标准指标")
        item["name"] = name
        scores.append(item)
    features = [
        dict(
            row=i,
            kind=str(r[0]),
            month=r[1],
            value=r[2],
            unit=r[3],
            description=r[4],
            url=r[6],
            note=r[7],
        )
        for i, r in records(sources)
    ]
    return dict(
        kind="rolling",
        vehicle=vehicle,
        maker=MAKERS[vehicle],
        rows=data,
        reference=scores,
        features=features,
        methods=[list(r[:8]) for _, r in records(methods)],
        accuracy=[list(r[:12]) for _, r in records(accuracy)],
        cutoff=data[len(raw) - 1]["month"],
        count=len(raw),
    )


def _battery(sheets: dict[str, list[tuple]]) -> dict:
    columns = (
        ("total", "lfp", "ncm", "other"),
        ("auto", "nev", "production", "share"),
        ("bev", "phev", "erev", "passenger", "commercial"),
        (
            "bev_kwh",
            "phev_kwh",
            "erev_kwh",
            "avg_kwh",
            "valid",
            "sample",
            "coverage",
            "n",
            "valid_rows",
            "missing",
            "mixed",
            "excluded",
            "averaged",
        ),
    )
    tables = [monthly(sheets[name]) for name in BAT]
    units = (
        ("动力电池装车量GWh", "LFP装车量GWh", "三元装车量GWh", "其他电池GWh"),
        (
            "汽车总销量(万辆)",
            "新能源汽车销量(万辆)",
            "新能源汽车产量(万辆)",
            "新能源渗透率(%)",
        ),
        (
            "BEV销量(万辆)",
            "PHEV销量(万辆)",
            "EREV销量(万辆)",
            "新能源乘用车销量(万辆)",
            "新能源商用车销量(万辆)",
        ),
        (
            "BEV平均电池容量kWh",
            "PHEV平均电池容量kWh",
            "EREV平均电池容量kWh",
            "乘用车平均容量kWh",
            "有效样本销量(辆)",
            "新能源样本销量(辆)",
            "有效样本销量覆盖率(%)",
        ),
    )
    for name, expected in zip(BAT, units):
        if sheets[name][3][1 : len(expected) + 1] != expected:
            raise ValueError(f"{name} 字段顺序或单位不符")
    data = []
    for group in zip(*tables, strict=True):
        month = group[0][1][0]
        item = {"month": month}
        for j, ((i, r), keys) in enumerate(zip(group, columns)):
            if r[0] != month or sheets[BAT[j]][3][0] != "月份":
                raise ValueError(f"{BAT[j]} 与装车量月份不一致")
            domain = (
                "battery",
                "industry" if "CAAM" in str(r[5]) else "wholesale",
                "structure",
                "capacity",
            )[j]
            nums = {k: numeric(r[idx], True) for idx, k in enumerate(keys, 1)}
            if (
                domain == "battery"
                and all(nums[k] is not None for k in ("total", "lfp", "ncm"))
                and nums["lfp"] + nums["ncm"] > nums["total"] + 0.11
            ):
                raise ValueError(f"{month} 装车量分项冲突")
            if (
                domain == "structure"
                and all(
                    nums[k] is not None for k in ("bev", "phev", "erev", "passenger")
                )
                and abs(nums["bev"] + nums["phev"] + nums["erev"] - nums["passenger"])
                > 0.21
            ):
                raise ValueError(f"{month} 乘用车动力结构分项冲突")
            if domain == "capacity" and (nums["valid"] or 0) > (nums["sample"] or 0):
                raise ValueError(f"{month} 容量有效销量超出样本")
            if domain == "structure" and all(
                nums[k] is not None for k in ("bev", "phev", "erev")
            ):
                if "狭义" not in str(r[6]) or "增程未单列" in str(r[6]):
                    raise ValueError(f"{month} 单列增程需要明确狭义插混口径")
            if any(v is not None and v < 0 for k, v in nums.items() if k != "other"):
                raise ValueError(f"{month} 出现负数")
            if domain == "capacity" and nums["sample"] and nums["valid"] is not None:
                if (
                    nums["coverage"] is None
                    or abs(100 * nums["valid"] / nums["sample"] - nums["coverage"])
                    > 0.011
                ):
                    raise ValueError(f"{month} 容量样本覆盖率冲突")
            url = r[(8, 8, 9, 16)[j]]
            item[domain] = dict(
                values=nums,
                sheet=BAT[j],
                row=i,
                columns=list(sheets[BAT[j]][3][1 : len(keys) + 1]),
                urls=str(url).split(" | ") if url else [],
                scope=r[(6, 5, 6, 15)[j]],
                status=r[(5, 6, 7, 17)[j]],
            )
        data.append(item)
    return dict(kind="battery", rows=data, count=len(data), cutoff=data[-1]["month"])


def inspect_template(blob: bytes) -> dict | None:
    """普通 XLSX 走原路径，检测到教师表名时严格检查，不按首表猜测。"""
    with ZipFile(BytesIO(blob)) as z:
        if sum(i.file_size for i in z.infolist()) > 128 * 1024 * 1024:
            raise ValueError("工作簿解压体积过大")
        meta = z.read("xl/workbook.xml").decode("utf-8-sig")
        if not (
            any(name in meta for name in BAT) or sum(name in meta for name in CAR) >= 2
        ):
            return None
        if len(blob) > 4 * 1024 * 1024:
            raise ValueError("教师模板超过 4 MB")
    return _read_book(blob)


@lru_cache(maxsize=10)
def _read_book(blob: bytes) -> dict:
    book = load_workbook(
        BytesIO(blob), read_only=True, data_only=True, keep_links=False
    )
    try:
        expected = CAR if CAR[0] in book.sheetnames else BAT
        if not set(expected) <= set(book.sheetnames):
            raise ValueError(
                "教师模板缺少 "
                + "、".join(sorted(set(expected) - set(book.sheetnames)))
            )
        sheets = {}
        for name in expected:
            ws = book[name]
            if (ws.max_row or 0) > 350 or (ws.max_column or 0) > 100:
                raise ValueError("教师模板表格尺寸异常")
            sheets[name] = list(
                ws.iter_rows(
                    max_col=18, max_row=min(ws.max_row or 350, 350), values_only=True
                )
            )
            if any(
                not isinstance(v, (str, int, float, type(None)))
                or (isinstance(v, str) and len(v) > 5000)
                for row in sheets[name]
                for v in row
            ):
                raise ValueError("教师表含不支持的类型或过长文本")
        obj = _car(sheets) if expected == CAR else _battery(sheets)
        return dict(
            **obj,
            sha256=sha256(blob).hexdigest(),
            sheets=book.sheetnames,
            time_range=obj["rows"][0]["month"] + " ~ " + obj["rows"][-1]["month"],
        )
    finally:
        book.close()
