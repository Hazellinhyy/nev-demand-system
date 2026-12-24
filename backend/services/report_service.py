"""即时导出与已保存报告共用渲染器。历史导出只接收已授权的记录。"""

from __future__ import annotations

import json
import re
from io import BytesIO
from typing import Optional

from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .experiment_service import run_compare_models

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_CAVEAT = "销量用于近似衡量需求。车系榜单样本可能无法代表全国总量。缺月不补零，售价不参与拟合。"
_METRICS = ("algorithm", "mae", "rmse", "mape", "smape", "status")
_RESEARCH_TABLES = {
    "series": "月度序列",
    "scores": "模型评分",
    "details": "逐项明细",
    "reference": "教师原始指标",
    "later": "样本外实绩核验",
    "events": "外部特征",
    "checks": "逐月对账",
    "vehicles": "车系样本区间",
}
_LABELS = {
    "vehicle": "车型",
    "energy_type": "能源筛选",
    "horizon": "期数",
    "algorithm": "算法",
    "as_of": "数据截止月",
    "version_key": "版本标识",
    "source_digest": "来源摘要",
    "version_digest": "市场版本摘要",
    "specs_file_digest": "参数文件摘要",
    "spec_digest": "在售增量参数摘要",
    "published_snapshots": "已接收销量快照摘要",
    "input_digest": "输入摘要",
    "base_file_digest": "销量文件摘要",
    "spec_revision": "参数版本",
    "added_months": "增量月份",
    "train_start": "训练期起",
    "train_end": "训练期止",
    "test_start": "测试期起",
    "test_end": "测试期止",
    "executed_at": "执行时间（UTC）",
    "parameters": "模型参数",
    "libraries": "运行环境",
}


def _response(output: BytesIO, filename: str, mime: str) -> StreamingResponse:
    output.seek(0)
    return StreamingResponse(
        output,
        media_type=mime,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "Cache-Control": "private, no-store",
        },
    )


def _text(value):
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False)
    return value


def _sheet(book: Workbook, name: str, records: list[dict]) -> None:
    """忽略 Excel 的公式推断。过长的嵌套值可在完整快照中按顺序还原。"""
    if not records:
        return
    columns = list(dict.fromkeys(key for row in records for key in row))
    if not columns:
        return
    sheet = book.create_sheet(name)
    sheet.append(columns)
    widths = [max(12, len(str(key)) * 2 + 3) for key in columns]
    for cell in sheet[1]:
        cell.fill = PatternFill("solid", fgColor="115E59")
        cell.font = Font(bold=True, color="FFFFFF")
        cell.alignment = Alignment(vertical="center")
        cell.data_type = "s"
    sheet.row_dimensions[1].height = 24
    for index, row in enumerate(records, start=2):
        for i, key in enumerate(columns):
            value = _text(row.get(key))
            if isinstance(value, str):
                value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", value)
                if len(value) > 16000:
                    value = value[:100] + "…见完整快照"
            cell = sheet.cell(index, i + 1, value)
            if isinstance(value, str):
                cell.data_type = "s"
                widths[i] = min(64, max(widths[i], len(value) * 2 + 2))
                if len(value) > 32 and name != "完整快照":
                    cell.alignment = Alignment(wrap_text=True, vertical="top")
            elif isinstance(value, float):
                widths[i] = max(widths[i], 18)
    for i, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = sheet.dimensions


def _comparison_sheets(book: Workbook, comp: dict) -> None:
    models, n = comp["results"], comp["test_months"]
    labels, values = comp["history_labels"], comp["history_values"]
    _sheet(book, "算法对比", [{key: model.get(key) for key in _METRICS} for model in models])
    _sheet(
        book,
        "实验条件",
        [
            {
                "数据版本": comp["version"],
                "模式": comp["mode"],
                "说明": comp["date_note"],
                "车型": comp["vehicle"],
                "筛选": comp.get("energy_type") or "全部",
                "测试期起": labels[-n],
                "测试期止": labels[-1],
                "训练期起": labels[0],
                "训练期止": labels[-n - 1],
                "本次测试期最低 RMSE 算法": comp.get("best_by_rmse"),
                "指标说明": comp.get("protocol"),
                "适用范围": _CAVEAT,
                "参数版本": comp.get("spec_revision"),
                "来源摘要": comp.get("source_digest"),
                "市场版本摘要": comp.get("version_digest"),
                "参数文件摘要": comp.get("specs_file_digest"),
                "在售增量参数摘要": comp.get("spec_digest"),
                "已接收销量快照摘要": comp.get("published_snapshots"),
                "输入摘要": comp.get("input_digest"),
                "销量文件摘要": comp.get("base_file_digest"),
            }
        ],
    )
    _sheet(
        book,
        "回测明细",
        [
            {
                "月份": month,
                "真实销量": actual,
                "算法": model["algorithm"],
                "回测预测": pred,
                "未取整预测": raw,
            }
            for model in models
            for month, actual, pred, raw in zip(
                labels[-n:],
                values[-n:],
                model["validation_forecast"],
                model.get("validation_forecast_raw") or [None] * n,
            )
        ],
    )
    _sheet(book, "销量与能源依据", comp["observations"])
    months = comp["forecast_labels"]
    if months:
        _sheet(
            book,
            "样本外推",
            [
                {"月份": month, "算法": model["algorithm"], "预测销量": pred, "未取整预测": raw}
                for model in models
                for month, pred, raw in zip(
                    months, model["forecast"], model.get("forecast_raw") or [None] * len(months)
                )
            ],
        )
        _sheet(book, "预测月份", [{"月份": month, "预测车型": comp["vehicle"]} for month in months])
    _sheet(
        book,
        "历史数据",
        [{"月份": month, "历史销量": actual} for month, actual in zip(labels, values)],
    )


def _comparison_lines(comp: dict) -> list[str]:
    labels = comp["history_labels"]
    n = comp["test_months"]
    best = comp.get("best_by_rmse")
    lines = [
        f"实验对象为 {comp['vehicle']}，筛选范围为 {comp.get('energy_type') or '全部能源类型'}。",
        f"数据版本为 {comp['version']}，参数版本为 {comp.get('spec_revision') or '未记录'}。",
        f"销量文件摘要 `{comp.get('base_file_digest') or '未记录'}`。",
        f"参数文件摘要 `{comp.get('specs_file_digest') or '未记录'}`。",
        f"市场版本摘要 `{comp.get('version_digest') or '未记录'}`。",
        f"在售增量参数摘要 `{comp.get('spec_digest') or '未记录'}`。",
        f"已接收销量快照摘要 `{_text(comp.get('published_snapshots')) or '未记录'}`。",
        f"输入摘要 `{comp.get('input_digest') or '未记录'}`。",
        f"训练期从 {labels[0]} 至 {labels[-n - 1]}，测试期从 {labels[-n]} 至 {labels[-1]}。",
        "",
        "## 实验方法",
        "",
        comp["protocol"],
        "",
        "## 算法对比结果",
        "",
        "| 算法 | MAE | RMSE | MAPE (%) | sMAPE (%) | 状态 |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for model in comp["results"]:
        lines.append(_markdown_row([model.get(key) for key in _METRICS]))
    lines.extend(
        [
            "",
            f"本次测试区间内 RMSE 最低的可用算法为 **{best}**。"
            if best
            else "本次测试区间没有可参与选优的算法。",
        ]
    )
    if not comp["forecast_labels"]:
        lines.extend(["", "仅进行历史回测，无外推区间。"])
    elif best:
        model = next(row for row in comp["results"] if row["algorithm"] == best)
        lines.extend(["", "## 样本外推", "", "| 月份 | 预测销量（辆） |", "|---|---:|"])
        lines.extend(
            f"| {month} | {value:,} |"
            for month, value in zip(comp["forecast_labels"], model["forecast"])
        )
    return lines + ["", "## 适用范围", "", _CAVEAT]


def _markdown_row(values) -> str:
    cells = [
        str(_text(value) if value is not None else "—")
        .replace("|", "\\|")
        .replace("\n", " ")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        for value in values
    ]
    return "| " + " | ".join(cells) + " |"


def _metadata(run: dict) -> dict:
    config = run["config"]
    research = run["result"].get("research") or {}
    provenance = {}
    if run["kind"] in {"battery", "rolling"}:
        inputs = research.get("inputs") or {}
        provenance = {
            "方法与限制": research.get("protocol"),
            "计量单位": "GWh" if run["kind"] == "battery" else "辆",
            "评分口径": "sMAPE 和 WAPE 为小数比例。窗口 0 汇总全部完整路径，偏差按预测减实绩计算。",
            "原表摘要": (inputs.get("book") or {}).get("sha256"),
            "补证批次": inputs.get("release_id") or "内置核验包",
            "补证摘要": inputs.get("supplement_hash"),
        }
    return {
        "实验编号": run["id"],
        "报告名称": run["title"],
        "实验类型": run["kind"],
        "数据版本": run.get("data_version") or "未知",
        "执行人": config.get("executed_by") or run["username"],
        "保存时间（UTC）": run["created_at"],
        "原实验编号": run["parent_id"],
        "资料状态": "仅摘要，缺少完整明细"
        if run["summary_only"]
        else ("完整快照" if run["can_rerun"] else "历史明细，未验证原始输入"),
        **{label: config.get(key) for key, label in _LABELS.items() if key in config},
        **provenance,
    }


def _full_json(run: dict) -> str:
    # Excel 存储小数和单元格长度有限，追加逐段原始 JSON 以便精确复核。
    return json.dumps(run["result"], ensure_ascii=False, indent=2)


def saved_excel_response(run: dict) -> StreamingResponse:
    book = Workbook()
    book.remove(book.active)
    _sheet(book, "报告信息", [{"字段": k, "内容": v} for k, v in _metadata(run).items()])
    _sheet(book, "指标摘要", [{"指标": k, "数值": v} for k, v in run["metrics"].items()])
    if not run["summary_only"]:
        if run["kind"] == "compare":
            _comparison_sheets(book, run["result"]["comparison"])
        else:
            research = run["result"]["research"]
            for key, name in _RESEARCH_TABLES.items():
                _sheet(book, name, research.get(key) or [])
    raw = _full_json(run)
    _sheet(
        book,
        "完整快照",
        [
            {"片段序号": i // 15000 + 1, "原始 JSON（按序拼接）": raw[i : i + 15000]}
            for i in range(0, len(raw), 15000)
        ],
    )
    output = BytesIO()
    book.save(output)
    return _response(output, f"nev_run_{run['id']}.xlsx", _XLSX)


def saved_markdown_response(run: dict) -> StreamingResponse:
    lines = [
        f"# 实验报告 #{run['id']}",
        "",
        "| 字段 | 内容 |",
        "|---|---|",
        *[_markdown_row(pair) for pair in _metadata(run).items()],
    ]
    if run["summary_only"]:
        lines += ["", "这条记录仅保存了摘要，无法还原完整实验明细。"]
    elif run["kind"] == "compare":
        lines += ["", *_comparison_lines(run["result"]["comparison"])]
    else:
        research = run["result"]["research"]
        for key, name in _RESEARCH_TABLES.items():
            rows = research.get(key) or []
            if rows:
                cols = list(dict.fromkeys(k for row in rows for k in row))
                lines.extend(
                    ["", f"## {name}", "", _markdown_row(cols), _markdown_row(["---"] * len(cols))]
                )
                lines.extend(_markdown_row([row.get(k) for k in cols]) for row in rows)
    if run["metrics"]:
        lines.extend(["", "## 指标摘要", "", "| 指标 | 结果 |", "|---|---|"])
        lines.extend(_markdown_row(pair) for pair in run["metrics"].items())
    lines.extend(["", "## 原始快照", "", "```json", _full_json(run), "```", ""])
    return _response(
        BytesIO("\n".join(lines).encode("utf-8-sig")), f"nev_run_{run['id']}.md", "text/markdown"
    )


def build_experiment_excel_response(
    vehicle: str,
    horizon: int = 6,
    energy_type: Optional[str] = None,
) -> StreamingResponse:
    comp = run_compare_models(vehicle, horizon, energy_type)
    book = Workbook()
    book.remove(book.active)
    _comparison_sheets(book, comp)
    output = BytesIO()
    book.save(output)
    return _response(output, "nev_experiment_report.xlsx", _XLSX)


def build_experiment_markdown_response(
    vehicle: str,
    horizon: int = 6,
    energy_type: Optional[str] = None,
) -> StreamingResponse:
    comp = run_compare_models(vehicle, horizon, energy_type)
    lines = ["# 新能源汽车市场需求预测实验报告", "", *_comparison_lines(comp)]
    return _response(
        BytesIO("\n".join(lines).encode("utf-8-sig")), "nev_experiment_report.md", "text/markdown"
    )
