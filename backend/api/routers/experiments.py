from __future__ import annotations

from typing import Optional
from fastapi import APIRouter, Depends, Query

from ...schemas.experiments import (
    CompareModelsResponse,
    PublishForecastRunResponse,
    SaveForecastRunResponse,
)
from ...services.experiment_service import (
    list_experiment_runs,
    run_compare_models,
    save_experiment_run,
    set_experiment_run_publish_state,
)
from ..dependencies import current_user, require_admin, require_analyst

router = APIRouter(tags=["experiments"])


@router.get("/api/compare", response_model=CompareModelsResponse)
def compare_models(
    vehicle: str,
    horizon: int = Query(6, ge=1, le=12),
    energy_type: Optional[str] = None,
    user=Depends(require_analyst),
):
    return run_compare_models(
        vehicle=vehicle, horizon=horizon, energy_type=energy_type
    )


@router.post("/api/forecast-runs", response_model=SaveForecastRunResponse)
def save_forecast_run(payload: dict, user=Depends(require_analyst)):
    return save_experiment_run(payload, user)


@router.get("/api/forecast-runs")
def forecast_runs(user=Depends(current_user)):
    return list_experiment_runs(user)


@router.patch(
    "/api/admin/forecast-runs/{run_id}/publish",
    response_model=PublishForecastRunResponse,
)
def publish_forecast_run(
    run_id: int, payload: dict, user=Depends(require_admin)
):
    return set_experiment_run_publish_state(run_id, payload, user)
