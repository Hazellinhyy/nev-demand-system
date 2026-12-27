"""基于已归档预测的条件试算。只计算两套库存余额，不修改预测或触发采购。"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal

from ..schemas.inventory import (
    MAX_QUANTITY,
    InventoryRequest,
    InventoryResult,
    InventoryRow,
    check_months,
)


def calculate_plan(
    request: InventoryRequest,
    forecast_labels: Sequence[str],
    forecast_values: Sequence[int],
    *,
    run_id: int,
    market_cutoff: str,
    current_month: str,
    version_changed: bool,
) -> InventoryResult:
    """从所选月开始试算至预测期末。两套情景均先到货再销售，缺车不结转。"""
    check_months(forecast_labels)
    if len(forecast_labels) != len(forecast_values) or any(
        type(v) is not int or not 0 <= v <= MAX_QUANTITY for v in forecast_values
    ):
        raise ValueError("归档预测销量须逐月完整，且为 0 至 1 亿之间的整数辆数")
    start = len(forecast_labels) - len(request.months)
    if start < 0 or [row.month for row in request.months] != list(forecast_labels[start:]):
        raise ValueError("请从所选预测月份起逐月填写至归档预测的最后一个月")

    confirmed = planned = request.opening_stock
    rows = []
    for i, item in enumerate(request.months):
        market_sales = forecast_values[start + i]
        demand = item.demand
        if demand is None:
            if request.share_percent is None:
                raise ValueError("未指定需求的月份须提供份额")
            scaled = Decimal(str(request.share_percent)) * market_sales / 100
            demand = int(scaled.to_integral_value(rounding=ROUND_HALF_UP))

        # 对照情景不沿用任何建议到货，独立滚存各月结余。
        balance = confirmed + item.incoming - demand
        shortage = max(-balance, 0)
        confirmed = max(balance, 0)

        opening = planned
        balance = opening + item.incoming - demand
        order_index = i - request.lead_months
        additional = max(request.target_stock - balance, 0) if order_index >= 0 else 0
        planned = max(balance + additional, 0)
        rows.append(
            InventoryRow(
                month=item.month,
                market_sales=market_sales,
                demand=demand,
                manual=item.demand is not None,
                incoming=item.incoming,
                shortage=shortage,
                opening=opening,
                additional=additional,
                order_month=request.months[order_index].month if additional else None,
                unmet=max(-balance - additional, 0),
                closing=planned,
            )
        )
    return InventoryResult(
        run_id=run_id,
        market_cutoff=market_cutoff,
        current_month=current_month,
        version_changed=version_changed,
        total_demand=sum(row.demand for row in rows),
        total_shortage=sum(row.shortage for row in rows),
        total_additional=sum(row.additional for row in rows),
        total_unmet=sum(row.unmet for row in rows),
        rows=rows,
    )
