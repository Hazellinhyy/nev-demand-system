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

from ..schemas.inventory import InventoryRequest, InventoryResponse
from .experiment_service import run_compare_models

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_CAVEAT = "原始统计口径未确认。销量用于近似衡量需求。车系榜单样本可能无法代表全国总量。缺月不补零，售价不参与拟合。"
_METRICS = ("algorithm", "mae", "rmse", "mape", "smape", "status")
_RESEARCH_TABLES = {
    "series": "月度序列",
    "scores": "模型评分",
    "details": "逐项明细",
    "reference": "对照模型指标",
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
    "train_start": "训练期起",
    "train_end": "训练期止",
    "test_start": "测试期起",
    "test_end": "测试期止",
    "executed_at": "执行时间（UTC）",
}
_REPRODUCTION = {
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
    "parameters": "模型参数",
    "libraries": "运行环境",
}


_TYPES = {"single": "单车预测", "rolling": "滚动回测", "battery": "电池需求", "compare": "模型比较"}
_COLUMNS = {
    "name": "模型",
    "algorithm": "算法",
    "status": "状态",
    "horizon": "窗口（月）",
    "count": "计分数",
    "mae": "MAE",
    "rmse": "RMSE",
    "mape": "MAPE",
    "smape": "sMAPE",
    "wape": "WAPE",
    "bias": "ME 偏差",
    "mase": "季节 MASE",
    "MASE_seasonal": "季节 MASE",
    "ME_Bias": "ME 偏差",
    "composite": "综合分",
    "step": "步序",
    "month": "月份",
    "actual": "实绩",
    "origin": "预测起点",
    "scale": "季节尺度",
    "teacher_one": "对照销量预测",
    "teacher_two": "对照修正预测",
    "stage_one": "销量回归",
    "stage_two": "特征修正",
    "source": "来源",
    "future": "样本区间",
    "forecast": "全国预测",
    "passenger_gwh": "乘用车折算",
    "basis": "容量基准月",
    "vehicle": "车系",
    "low": "下限 GWh",
    "high": "上限 GWh",
    "sales": "销量（辆）",
    "observed": "后续实绩",
    "available": "可用月",
    "kind": "特征类型",
    "value": "数值",
    "unit": "单位",
    "url": "来源链接",
    "teacher": "样本销量",
    "project": "市场销量",
    "external": "外部记录",
    "reconstructed": "累计复算",
    "year_total": "年内累计",
    "published": "发布日期",
    "row": "记录行",
    "energy": "能源类别",
    "start": "上市月份",
    "kwh": "容量（kWh）",
    "阶段一 · 销量回归": "销量回归",
    "阶段二 · 特征修正": "特征修正",
}
_VALUES = {
    "教师阶段一": "对照销量预测",
    "教师阶段二": "对照修正预测",
    "旧基准": "基准模型",
    "阶段一 · 销量回归": "销量回归",
    "阶段二 · 特征修正": "特征修正",
    "项目实绩": "市场实绩",
    "price_level_median_wan": "价格中位数（万元）",
    "attention_score": "关注度",
    "review_signal": "评价信号",
    "launch_refit_event": "上市或改款",
    "policy": "政策",
}


def _version(record: dict) -> str:
    return {"baseline": "基准数据集", "extended": "最新发布版本"}.get(
        str(record.get("version_key")), "历史数据集"
    )


def _value(key, value):
    if key == "future":
        return "样本外" if value else "样本内"
    if key == "status" and str(value).startswith("不可用："):
        return "模型暂不可用"
    if isinstance(value, str):
        return _VALUES.get(value, value)
    return value


def _research_tables(research: dict):
    for key, title in _RESEARCH_TABLES.items():
        rows = research.get(key) or []
        if rows:
            yield (
                title,
                [
                    {
                        _COLUMNS.get(k, k): _value(k, v)
                        for k, v in row.items()
                        if k not in {"configs", "digest"}
                    }
                    for row in rows
                ],
            )
        if key == "vehicles":
            configs = [
                {
                    "车系": row["vehicle"],
                    **{
                        ("配置名称" if k == "name" else _COLUMNS[k]): v
                        for k, v in cfg.items()
                        if k in _COLUMNS
                    },
                }
                for row in rows
                for cfg in row.get("configs", [])
            ]
            if configs:
                yield "车系配置", configs


def _metrics(run):
    return {
        _COLUMNS[k]: _value(k, v)
        for k, v in run["metrics"].items()
        if k in _COLUMNS and not isinstance(v, (dict, list))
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


def _workbook() -> Workbook:
    book = Workbook()
    book.remove(book.worksheets[0])
    return book


def _workbook_response(book: Workbook, filename: str) -> StreamingResponse:
    output = BytesIO()
    book.save(output)
    return _response(output, filename, _XLSX)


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


def _comparison_sheets(book: Workbook, comp: dict, include_reproduction: bool = True) -> None:
    models, n = comp["results"], comp["test_months"]
    labels, values = comp["history_labels"], comp["history_values"]
    _sheet(
        book,
        "算法对比",
        [{_COLUMNS[key]: _value(key, model.get(key)) for key in _METRICS} for model in models],
    )
    _sheet(
        book,
        "实验条件",
        [
            {
                "数据版本": _version(comp),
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
            }
        ],
    )
    if include_reproduction:
        conditions = book["实验条件"]
        for key, label in _REPRODUCTION.items():
            if key in comp:
                i = conditions.max_column + 1
                conditions.cell(1, i, label)
                conditions.cell(2, i, _text(comp[key]))
                column = conditions.column_dimensions[get_column_letter(i)]
                column.hidden = True
                column.outlineLevel = 1
                column.width = 50
    for title, rows in _comparison_details(comp):
        _sheet(book, title, rows)
    months = comp["forecast_labels"]
    if months:
        _sheet(book, "预测月份", [{"月份": month, "预测车型": comp["vehicle"]} for month in months])
    _sheet(
        book,
        "历史数据",
        [{"月份": month, "历史销量": actual} for month, actual in zip(labels, values)],
    )


def _comparison_details(comp: dict):
    models, n = comp["results"], comp["test_months"]
    yield (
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
                comp["history_labels"][-n:],
                comp["history_values"][-n:],
                model["validation_forecast"],
                model.get("validation_forecast_raw") or [None] * n,
            )
        ],
    )
    yield "销量与能源依据", comp["observations"]
    months = comp["forecast_labels"]
    if months:
        yield (
            "样本外推",
            [
                {"月份": month, "算法": model["algorithm"], "预测销量": pred, "未取整预测": raw}
                for model in models
                for month, pred, raw in zip(
                    months, model["forecast"], model.get("forecast_raw") or [None] * len(months)
                )
            ],
        )


def _comparison_lines(comp: dict) -> list[str]:
    labels = comp["history_labels"]
    n = comp["test_months"]
    best = comp.get("best_by_rmse")
    lines = [
        f"实验对象为 {comp['vehicle']}，筛选范围为 {comp.get('energy_type') or '全部能源类型'}。",
        f"数据版本为{_version(comp)}。",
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
        lines.append(_markdown_row([_value(key, model.get(key)) for key in _METRICS]))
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
    lines.extend(["", "## 适用范围", "", _CAVEAT])
    for name, rows in _comparison_details(comp):
        lines.extend(_markdown_table("各模型样本外推" if name == "样本外推" else name, rows))
    return lines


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


def _markdown_table(name: str, rows: list[dict]) -> list[str]:
    if not rows:
        return []
    cols = list(dict.fromkeys(k for row in rows for k in row))
    return [
        "",
        f"## {name}",
        "",
        _markdown_row(cols),
        _markdown_row(["---"] * len(cols)),
        *[_markdown_row([row.get(k) for k in cols]) for row in rows],
    ]


def _metadata(run: dict) -> dict:
    config = run["config"]
    research = run["result"].get("research") or {}
    provenance = {}
    if run["kind"] in {"battery", "rolling"}:
        inputs = research.get("inputs") or {}
        provenance = {
            "方法与限制": (research.get("protocol") or "").replace(
                "教师原值单独展示，系统使用独立岭回归，非教师模型的精确复刻。",
                "对照预测单独展示，销量回归和特征修正使用独立拟合的岭回归。",
            ),
            "计量单位": "GWh" if run["kind"] == "battery" else "辆",
            "评分口径": "sMAPE 和 WAPE 为小数比例。窗口 0 汇总全部完整路径，偏差按预测减实绩计算。",
            "补充资料": f"批次 #{inputs['release_id']}"
            if inputs.get("release_id")
            else "基准补充资料",
        }
    return {
        "实验编号": run["id"],
        "报告名称": run["title"],
        "实验类型": _TYPES[run["kind"]],
        "数据版本": _version(config),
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


def _reproduction(config: dict) -> dict:
    return {label: config[key] for key, label in _REPRODUCTION.items() if key in config}


def _append_reproduction(lines: list[str], config: dict, run: dict | None = None):
    lines.extend(
        ["<details>", "<summary>实验复现信息</summary>", "", "| 字段 | 内容 |", "|---|---|"]
    )
    lines.extend(_markdown_row(pair) for pair in _reproduction(config).items())
    if run:
        lines.extend(["", "## 原始快照", "", "```json", _full_json(run), "```"])
    lines.extend(["", "</details>", ""])


def saved_pdf_response(run: dict) -> StreamingResponse:
    from fastapi import HTTPException

    from .single_export import pdf_bytes

    if run["kind"] != "single" or run["summary_only"]:
        raise HTTPException(409, "仅完整单车预测报告支持 PDF 导出")
    return _response(
        BytesIO(pdf_bytes(run["result"]["single"])), f"nev_run_{run['id']}.pdf", "application/pdf"
    )


def saved_excel_response(run: dict, *, include_reproduction: bool = True) -> StreamingResponse:
    if run["kind"] == "single":
        from .single_export import excel_bytes

        return _response(
            BytesIO(excel_bytes(run["result"]["single"])), f"nev_run_{run['id']}.xlsx", _XLSX
        )
    book = _workbook()
    _sheet(book, "报告信息", [{"字段": k, "内容": v} for k, v in _metadata(run).items()])
    _sheet(book, "指标摘要", [{"指标": k, "数值": v} for k, v in _metrics(run).items()])
    if not run["summary_only"]:
        if run["kind"] == "compare":
            _comparison_sheets(book, run["result"]["comparison"], include_reproduction)
        else:
            for name, rows in _research_tables(run["result"]["research"]):
                _sheet(book, name, rows)
    if include_reproduction:
        metadata = _reproduction(run["config"])
        if metadata:
            _sheet(book, "实验复现信息", [{"字段": k, "内容": v} for k, v in metadata.items()])
            book["实验复现信息"].sheet_state = "hidden"
        raw = _full_json(run)
        _sheet(
            book,
            "完整快照",
            [
                {"片段序号": i // 15000 + 1, "原始 JSON（按序拼接）": raw[i : i + 15000]}
                for i in range(0, len(raw), 15000)
            ],
        )
        book["完整快照"].sheet_state = "hidden"
    return _workbook_response(book, f"nev_run_{run['id']}.xlsx")


def saved_markdown_response(run: dict, *, include_reproduction: bool = True) -> StreamingResponse:
    lines = [
        f"# 实验报告 #{run['id']}",
        "",
        "| 字段 | 内容 |",
        "|---|---|",
        *[_markdown_row(pair) for pair in _metadata(run).items()],
    ]
    if run["summary_only"]:
        lines += ["", "这条记录仅保存了摘要，无法还原完整实验明细。"]
    elif run["kind"] == "single":
        data = run["result"]["single"]
        for key in ("source_note", "selection_note", "conclusion", "date_note"):
            lines.extend(["", data[key]])
        for title, key in (("历史实绩", "history"), ("未来预测", "forecast")):
            rows = [
                {"月份": m, "销量（辆）": v}
                for m, v in zip(data[key + "_labels"], data[key + "_values"], strict=True)
            ]
            lines.extend(_markdown_table(title, rows))
        if data["metrics"]:
            lines.extend(
                [
                    "",
                    f"留出验证模型为 {data['metrics']['validation_model']}，最近 {data['metrics']['test_months']} 个月用于验证。MAE 和 RMSE 单位为辆，MAPE 和 sMAPE 为百分比。",
                ]
            )
    elif run["kind"] == "compare":
        lines += ["", *_comparison_lines(run["result"]["comparison"])]
    else:
        for name, rows in _research_tables(run["result"]["research"]):
            lines.extend(_markdown_table(name, rows))
    metrics = _metrics(run)
    if metrics:
        lines.extend(["", "## 指标摘要", "", "| 指标 | 结果 |", "|---|---|"])
        lines.extend(_markdown_row(pair) for pair in metrics.items())
    lines.append("")
    if include_reproduction:
        _append_reproduction(lines, run["config"], run)
    return _response(
        BytesIO("\n".join(lines).encode("utf-8-sig")), f"nev_run_{run['id']}.md", "text/markdown"
    )


def build_experiment_excel_response(
    vehicle: str,
    horizon: int = 6,
    energy_type: Optional[str] = None,
    version_digest: str | None = None,
) -> StreamingResponse:
    comp = run_compare_models(vehicle, horizon, energy_type, version_digest=version_digest)
    book = _workbook()
    _comparison_sheets(book, comp)
    return _workbook_response(book, "nev_experiment_report.xlsx")


def build_experiment_markdown_response(
    vehicle: str,
    horizon: int = 6,
    energy_type: Optional[str] = None,
    version_digest: str | None = None,
) -> StreamingResponse:
    comp = run_compare_models(vehicle, horizon, energy_type, version_digest=version_digest)
    lines = ["# 新能源汽车市场需求预测实验报告", "", *_comparison_lines(comp)]
    lines.append("")
    _append_reproduction(lines, comp)
    return _response(
        BytesIO("\n".join(lines).encode("utf-8-sig")), "nev_experiment_report.md", "text/markdown"
    )


def inventory_excel_response(
    report: dict, params: InventoryRequest, plan: InventoryResponse
) -> StreamingResponse:
    """试算依据与逐月到货计划独立交付，经营输入不混入原预测档案。"""
    book = _workbook()
    info = {
        "用途": "按月估算可售车源缺口，不构成采购单或交付承诺。",
        "单车报告编号": plan.run_id,
        "厂商 / 车系": f"{report['maker']} / {report['vehicle']}",
        "能源范围": report.get("energy_type") or "全部能源类型",
        "归档模型": report["model"],
        "归档市场版本": _version(report),
        "归档数据摘要": params.expected_digest,
        "本次所选市场版本": plan.market_version,
        "本次市场版本摘要": plan.market_digest,
        "本次所选版本数据截至": plan.market_cutoff,
        "当前版本与归档": "不同，沿用原预测" if plan.version_changed else "相同",
        "本月（北京时间）": plan.current_month,
        "试算起月": params.opening_month,
        "时间口径": "以起月月初为决策点。过去或已有市场实绩的月份仅供复盘。本月需用月初库存。",
        "月初可售（辆）": params.opening_stock,
        "月末库存目标（辆）": params.target_stock,
        "到货提前期（月）": params.lead_months,
        "本店假设份额（%）": params.share_percent if params.share_percent is not None else "未使用",
        "需求依据": "按月手填优先，空白按归档预测乘自填份额四舍五入，门店需求均为假设。",
        "对照口径": "仅计确定到货，缺车量按月累计，当月未满足的需求不转入下月。",
        "补货口径": "假设月内销售前到货。建议到货补足需求和目标库存，提前期不足时不追加。",
        "累计需求（辆）": plan.total_demand,
        "不追加时缺车（辆）": plan.total_shortage,
        "建议追加（辆）": plan.total_additional,
        "追加后仍缺（辆）": plan.total_unmet,
        "试算摘要": plan.plan_digest,
    }
    _sheet(book, "试算依据", [{"项目": k, "内容": v} for k, v in info.items()])
    _sheet(
        book,
        "逐月计划",
        [
            {
                "月份": row.month,
                "市场预测（辆）": row.market_sales,
                "门店需求（辆）": row.demand,
                "需求依据": "手填" if row.manual else "份额估算",
                "确定到货（辆）": row.incoming,
                "不追加时缺车（辆）": row.shortage,
                "试算期初（辆）": row.opening,
                "建议追加到货（辆）": row.additional,
                "最晚下单月": row.order_month,
                "追加后仍缺（辆）": row.unmet,
                "试算期末（辆）": row.closing,
            }
            for row in plan.rows
        ],
    )
    for index in range(2, len(info) + 2):
        book["试算依据"].row_dimensions[index].height = 34
    return _workbook_response(book, f"nev_inventory_{plan.run_id}.xlsx")
