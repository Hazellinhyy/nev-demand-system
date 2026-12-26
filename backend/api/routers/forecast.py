from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from ...schemas.experiments import SaveForecastRunResponse
from ...schemas.forecast import ForecastHistoryResponse, ForecastResponse, SingleReportRequest
from ...services.experiment_service import create_single_report
from ...services.forecast_service import AUTO_ALGORITHM, get_forecast, get_history
from ..dependencies import require_analyst

router = APIRouter(tags=["forecast"])


@router.post("/api/forecast/reports", response_model=SaveForecastRunResponse)
def single_report(payload: SingleReportRequest, user=Depends(require_analyst)):
    """服务器按当前版本计算，拒绝客户端提交预测值和误差。"""
    return create_single_report(user, payload)


@router.get("/api/forecast/history", response_model=ForecastHistoryResponse)
def forecast_history(
    vehicle: str,
    energy_type: Optional[str] = None,
    user=Depends(require_analyst),
):
    """只返回车型最近一段连续销量，供选择预测周期和算法前核对样本。"""
    return get_history(vehicle=vehicle, energy_type=energy_type)


@router.get("/api/forecast", response_model=ForecastResponse)
def forecast(
    vehicle: str,
    horizon: int = Query(6, ge=1, le=12),
    energy_type: Optional[str] = None,
    # 默认自动选择；传入模型比较中的算法名称时，用同一套算法和参数生成单车预测。
    algorithm: str = Query(AUTO_ALGORITHM, max_length=40),
    user=Depends(require_analyst),
):
    return get_forecast(
        vehicle=vehicle, horizon=horizon, energy_type=energy_type, algorithm=algorithm
    )
