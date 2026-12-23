from __future__ import annotations

from io import BytesIO
from typing import Optional

import pandas as pd
from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from .experiment_service import run_compare_models
from .market_service import data_label, get_filters


def build_experiment_excel_response(
    vehicle: str,
    horizon: int = 6,
    energy_type: Optional[str] = None,
) -> StreamingResponse:
    result = run_compare_models(vehicle, horizon, energy_type)
    rows = [
        {
            k: r.get(k)
            for k in ("algorithm", "mae", "rmse", "mape", "smape", "status")
        }
        for r in result["results"]
    ]
    if energy_type and energy_type not in get_filters()["energy_types"]:
        raise HTTPException(400, "能源类型不正确")
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        pd.DataFrame(rows).to_excel(writer, sheet_name="算法对比", index=False)
        pd.DataFrame(
            [
                {
                    "数据版本": result["version"],
                    "模式": result["mode"],
                    "说明": result["date_note"],
                    "车型": vehicle,
                    "筛选": energy_type or "全部",
                    "测试期起": result["history_labels"][-result["test_months"]],
                    "测试期止": result["history_labels"][-1],
                }
            ]
        ).to_excel(writer, sheet_name="实验条件", index=False)
        pd.DataFrame(
            [
                {
                    "月份": month,
                    "真实销量": y,
                    "算法": r["algorithm"],
                    "回测预测": pred,
                }
                for r in result["results"]
                for month, y, pred in zip(
                    result["history_labels"][-result["test_months"] :],
                    result["history_values"][-result["test_months"] :],
                    r["validation_forecast"],
                )
            ]
        ).to_excel(writer, sheet_name="回测明细", index=False)
        pd.DataFrame(result["observations"]).to_excel(
            writer, sheet_name="销量与能源依据", index=False
        )
        if result["forecast_labels"]:
            pd.DataFrame(
                [
                    {
                        "月份": month,
                        "算法": r["algorithm"],
                        "预测销量": value,
                    }
                    for r in result["results"]
                    if r["forecast"]
                    for month, value in zip(
                        result["forecast_labels"], r["forecast"]
                    )
                ]
            ).to_excel(writer, sheet_name="样本外推", index=False)
            pd.DataFrame(
                {
                    "月份": result["forecast_labels"],
                    "预测车型": [vehicle] * horizon,
                }
            ).to_excel(writer, sheet_name="预测月份", index=False)
        pd.DataFrame(
            {
                "月份": result["history_labels"],
                "历史销量": result["history_values"],
            }
        ).to_excel(writer, sheet_name="历史数据", index=False)
    output.seek(0)
    headers = {
        "Content-Disposition": "attachment; filename*=UTF-8''nev_experiment_report.xlsx"
    }
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=headers,
    )


def build_experiment_markdown_response(
    vehicle: str,
    horizon: int = 6,
    energy_type: Optional[str] = None,
) -> StreamingResponse:
    result = run_compare_models(vehicle, horizon, energy_type)
    valid = [r for r in result["results"] if r["mae"] is not None]
    lines = [
        "# 新能源汽车市场需求预测实验报告",
        "",
        f"数据版本为 {data_label()}。五月对照表用于车系历史衔接，月销量保留来源记录。售价不参与模型拟合。",
        "",
        f"样本范围为 {energy_type or '全部能源类型'}，使用销量作为需求的近似指标。",
        "",
        f"训练期从 {result['history_labels'][0]} 至 {result['history_labels'][-result['test_months'] - 1]}，测试期从 {result['history_labels'][-result['test_months']]} 至 {result['history_labels'][-1]}。",
        "",
        f"- 实验对象：{vehicle}",
        f"- 历史样本：{result['history_months']}个月",
        f"- {result['mode']}。{result['date_note']}",
        f"- 回测测试集：最近{result['test_months']}个月",
        "",
        "## 实验方法",
        result["protocol"],
        "",
        "## 算法对比结果",
        "",
        "| 算法 | MAE | RMSE | MAPE(%) | sMAPE(%) | 状态 |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for r in result["results"]:
        lines.append(
            f"| {r['algorithm']} | {r['mae'] if r['mae'] is not None else '—'} | {r['rmse'] if r['rmse'] is not None else '—'} | {r['mape'] if r['mape'] is not None else '—'} | {r['smape'] if r['smape'] is not None else '—'} | {r['status']} |"
        )
    lines += [
        "",
        "## 当前回测表现",
        f"在本次时间切分下，RMSE最低的可用算法为：**{result['best_by_rmse'] or '暂无可用算法'}**。该结论仅适用于当前车型、数据版本与测试区间，不代表对其他车型或未来期间具有同样效果。",
        "",
        "## 样本外推",
        "| 月份 | 预测算法结果 |",
        "|---|---:|",
    ]
    if not result["forecast_labels"]:
        lines = lines[:-3] + ["仅进行历史回测，无外推区间。"]
    if result["best_by_rmse"]:
        best = next(
            x for x in valid if x["algorithm"] == result["best_by_rmse"]
        )
        lines += [
            f"| {m} | {v:,} |"
            for m, v in zip(result["forecast_labels"], best["forecast"])
        ]
    lines += [
        "",
        "## 数据限制与解释",
        f"本次使用 {len(result['observations'])} 条榜单记录，汇总为 {result['history_months']} 个连续月份。历史同名不同编号的重叠记录已分列，同销量的先后顺序仅供展示。",
        "本实验基于上传的车型月度销量排名数据，并通过车型与汽车之家参数表匹配能源类型。未匹配记录不推断为新能源汽车；只保留最后一段连续观测，上市、停售、改款及排名缺失可能影响结果。MAPE排除真实销量为0的月份，建议同时报告MAE、RMSE和sMAPE。模型参数为当前系统预设值，尚未进行全局网格搜索。",
        "",
        "## 论文使用提示",
        "请在论文中说明数据来源、筛选条件、训练/测试时间边界、模型参数与指标定义。测试期的误差只反映该时间段内的表现。",
    ]
    content = "\n".join(lines)
    return StreamingResponse(
        BytesIO(content.encode("utf-8-sig")),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''nev_experiment_report.md"
        },
    )
