from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query

from ...schemas.identifiers import RecordId
from ...schemas.inventory import InventoryRequest, InventoryResponse
from ...services.experiment_service import experiment_detail
from ...services.inventory_service import inventory_plan
from ...services.report_service import (
    build_experiment_excel_response,
    build_experiment_markdown_response,
    saved_excel_response,
    saved_markdown_response,
    saved_pdf_response,
)
from ..dependencies import current_user, require_analyst

router = APIRouter(tags=["reports"])


@router.get("/api/experiment/export.xlsx")
def export_experiment(
    vehicle: str,
    horizon: int = Query(6, ge=1, le=12),
    energy_type: Optional[str] = None,
    version_digest: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
    user=Depends(require_analyst),
):
    return build_experiment_excel_response(
        vehicle=vehicle, horizon=horizon, energy_type=energy_type, version_digest=version_digest
    )


@router.get("/api/experiment/report.md")
def experiment_report(
    vehicle: str,
    horizon: int = Query(6, ge=1, le=12),
    energy_type: Optional[str] = None,
    version_digest: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
    user=Depends(require_analyst),
):
    return build_experiment_markdown_response(
        vehicle=vehicle, horizon=horizon, energy_type=energy_type, version_digest=version_digest
    )


@router.post(
    "/api/forecast-runs/{run_id}/inventory-plan",
    response_model=InventoryResponse,
    responses={
        200: {
            "content": {
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {
                    "schema": {"type": "string", "format": "binary"}
                }
            }
        }
    },
)
def plan_inventory(
    run_id: RecordId,
    payload: InventoryRequest,
    output_format: Literal["json", "xlsx"] = Query("json", alias="format"),
    plan_digest: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
    user=Depends(require_analyst),
):
    """按归档单车预测做月度库存试算，经营数据不持久化。"""
    return inventory_plan(
        run_id, user, payload, export=output_format == "xlsx", plan_digest=plan_digest
    )


@router.get("/api/forecast-runs/{run_id}/export.xlsx")
def export_saved_experiment(run_id: RecordId, user=Depends(current_user)):
    return saved_excel_response(
        experiment_detail(run_id, user), include_reproduction=user["role"] in {"admin", "analyst"}
    )


@router.get("/api/forecast-runs/{run_id}/report.pdf")
def saved_forecast_pdf(run_id: RecordId, user=Depends(current_user)):
    return saved_pdf_response(experiment_detail(run_id, user))


@router.get("/api/forecast-runs/{run_id}/report.md")
def saved_experiment_report(run_id: RecordId, user=Depends(current_user)):
    return saved_markdown_response(
        experiment_detail(run_id, user), include_reproduction=user["role"] in {"admin", "analyst"}
    )
