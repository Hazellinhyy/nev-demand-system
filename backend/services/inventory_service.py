"""按授权的单车快照试算，不使用浏览器提交的市场销量，不创建经营台账。"""

from datetime import datetime

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from ..collection.oweidata import CST
from ..domain.inventory import calculate_plan
from ..repositories.experiment_repository import snapshot_digest
from ..schemas.inventory import InventoryRequest, InventoryResponse
from .experiment_service import verified_single
from .market_service import current_snapshot
from .report_service import inventory_excel_response


def inventory_plan(
    run_id: int,
    user: dict,
    payload: InventoryRequest,
    *,
    export: bool,
    plan_digest: str | None,
) -> InventoryResponse | StreamingResponse:
    original = verified_single(run_id, user)
    if original.get("version_digest") != payload.expected_digest:
        raise HTTPException(409, "报告与所选档案不一致，请重新打开报告。")
    if not original.get("forecast_labels") or not original.get("forecast_values"):
        raise HTTPException(409, "该报告没有可供试算的预测月份，请重新生成单车报告。")
    snapshot = current_snapshot()
    try:
        result = calculate_plan(
            payload,
            original["forecast_labels"],
            original["forecast_values"],
            run_id=run_id,
            market_cutoff=snapshot.cutoff.strftime("%Y-%m"),
            current_month=datetime.now(CST).strftime("%Y-%m"),
            version_changed=snapshot.version_digest != payload.expected_digest,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    # 输入不同也可能得到相同的补货数。导出时一并核对原始条件、版本和当月，防止跨月或跨版本误用。
    data = {
        **result.model_dump(),
        "market_version": snapshot.label,
        "market_digest": snapshot.version_digest,
    }
    digest = snapshot_digest(
        {
            "request": payload.model_dump(mode="json"),
            "result": data,
        }
    )
    plan = InventoryResponse.model_validate({**data, "plan_digest": digest})
    if not export:
        return plan
    if plan_digest != digest:
        raise HTTPException(409, "试算条件、当月或数据版本已变化，请重新试算后再导出。")
    return inventory_excel_response(original, payload, plan)
