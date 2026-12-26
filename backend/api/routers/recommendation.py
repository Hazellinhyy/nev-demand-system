from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ...schemas.recommendation import ModelRecommendation
from ...services.model_recommendation import get_recommendation
from ..dependencies import require_analyst

router = APIRouter(tags=["forecast"])


@router.get("/api/forecast/recommendation", response_model=ModelRecommendation)
def recommendation(
    vehicle: str = Query(min_length=1, max_length=100),
    horizon: int = Query(6, description="推荐周期，取 1、3、6 或 12 个月"),
    energy_type: str | None = Query(None, max_length=40),
    user=Depends(require_analyst),
):
    """在同一销量快照上回测四种预测期，给出所选周期可用于单车预测的算法。"""
    return get_recommendation(vehicle=vehicle, horizon=horizon, energy_type=energy_type)
