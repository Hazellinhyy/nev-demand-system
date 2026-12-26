from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Response

from ...schemas.recommendation import ModelRecommendation
from ...services.model_recommendation import get_recommendation
from ...services.recommendation_study import read_peer_study, read_rolling_study, read_study
from ..dependencies import require_analyst

router = APIRouter(tags=["forecast"])


@router.get("/api/forecast/recommendation/windows")
def rolling_study(study: Literal["rolling", "peer"] = "rolling", user=Depends(require_analyst)):
    """按九个三个月检验窗口展示新旧推荐规则、固定候选与两条朴素基线。"""
    return Response(
        content=read_peer_study() if study == "peer" else read_rolling_study(),
        media_type="application/json",
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/api/forecast/recommendation/study")
def study(user=Depends(require_analyst)):
    """固定时点的跨车系配对检验。档案在返回前逐字节校验，与当前市场筛选无关。"""
    return Response(
        content=read_study(),
        media_type="application/json",
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/api/forecast/recommendation", response_model=ModelRecommendation)
def recommendation(
    vehicle: str = Query(min_length=1, max_length=100),
    horizon: int = Query(6, description="推荐周期，取 1、3、6 或 12 个月"),
    energy_type: str | None = Query(None, max_length=40),
    user=Depends(require_analyst),
):
    """在同一销量快照上回测四种预测期，给出所选周期可用于单车预测的算法。"""
    return get_recommendation(vehicle=vehicle, horizon=horizon, energy_type=energy_type)
