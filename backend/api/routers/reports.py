from __future__ import annotations

from typing import Optional
from fastapi import APIRouter, Depends, Query

from ...services.report_service import (
    build_experiment_excel_response,
    build_experiment_markdown_response,
)
from ..dependencies import require_analyst

router = APIRouter(tags=["reports"])


@router.get("/api/experiment/export.xlsx")
def export_experiment(
    vehicle: str,
    horizon: int = Query(6, ge=1, le=12),
    energy_type: Optional[str] = None,
    user=Depends(require_analyst),
):
    return build_experiment_excel_response(
        vehicle=vehicle, horizon=horizon, energy_type=energy_type
    )


@router.get("/api/experiment/report.md")
def experiment_report(
    vehicle: str,
    horizon: int = Query(6, ge=1, le=12),
    energy_type: Optional[str] = None,
    user=Depends(require_analyst),
):
    return build_experiment_markdown_response(
        vehicle=vehicle, horizon=horizon, energy_type=energy_type
    )
