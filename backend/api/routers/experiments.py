from __future__ import annotations

from datetime import date
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, Query

from ...schemas.experiments import (
    CompareModelsResponse,
    ForecastOutcomes,
    PublishForecastRunResponse,
    SaveForecastRunResponse,
)
from ...schemas.identifiers import RecordId
from ...services.algorithm_catalog import algorithm_catalog
from ...services.experiment_service import (
    experiment_detail,
    list_experiment_runs,
    report_for_user,
    rerun_experiment,
    run_compare_models,
    save_experiment_run,
    set_experiment_run_publish_state,
)
from ...services.forecast_outcomes import get_outcomes
from ..dependencies import current_user, require_admin, require_analyst

router = APIRouter(tags=["experiments"])


@router.get("/api/compare", response_model=CompareModelsResponse)
def compare_models(
    vehicle: str,
    horizon: int = Query(6, ge=1, le=12),
    energy_type: Optional[str] = None,
    user=Depends(require_analyst),
):
    return run_compare_models(vehicle=vehicle, horizon=horizon, energy_type=energy_type, user=user)


@router.get("/api/algorithms")
def algorithms(user=Depends(current_user)):
    return algorithm_catalog()


@router.post("/api/forecast-runs", response_model=SaveForecastRunResponse)
def save_forecast_run(payload: dict, user=Depends(require_analyst)):
    return save_experiment_run(payload, user)


@router.get("/api/forecast-runs")
def forecast_runs(
    user=Depends(current_user),
    vehicle: str = "",
    energy_type: str = "",
    algorithm: str = "",
    username: str = "",
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    version: str = "",
    kind: Literal["", "compare", "rolling", "battery", "single"] = "",
    compact: bool = False,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[Optional[int], Query(ge=1, le=200)] = None,
):
    return list_experiment_runs(
        user,
        vehicle=vehicle,
        energy_type=energy_type,
        algorithm=algorithm,
        username=username,
        date_from=date_from,
        date_to=date_to,
        version=version,
        kind=kind,
        page=page,
        page_size=page_size,
        compact=compact,
    )


@router.get("/api/forecast-runs/{run_id}/outcomes", response_model=ForecastOutcomes)
def forecast_outcomes(run_id: RecordId, user=Depends(require_analyst)):
    """只读核对本人或管理员有权查看的单车报告，按本次市场版本匹配。"""
    return get_outcomes(run_id, user)


@router.get("/api/forecast-runs/{run_id}")
def forecast_run_detail(run_id: RecordId, user=Depends(current_user)):
    return report_for_user(experiment_detail(run_id, user), user)


@router.post("/api/forecast-runs/{run_id}/rerun", response_model=SaveForecastRunResponse)
def rerun_forecast_run(run_id: RecordId, user=Depends(require_analyst)):
    return rerun_experiment(run_id, user)


@router.patch(
    "/api/admin/forecast-runs/{run_id}/publish",
    response_model=PublishForecastRunResponse,
)
def publish_forecast_run(run_id: RecordId, payload: dict, user=Depends(require_admin)):
    return set_experiment_run_publish_state(run_id, payload, user)
