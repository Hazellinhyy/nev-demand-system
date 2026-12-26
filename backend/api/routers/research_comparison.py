from fastapi import APIRouter, Depends

from ...schemas.research_comparison import ComparisonOptions, ResearchComparison
from ...services.research_comparison import compare_research
from ..dependencies import require_analyst

router = APIRouter(prefix="/api/research", tags=["research"])


@router.post("/comparison", response_model=ResearchComparison)
def comparison(options: ComparisonOptions, user: dict = Depends(require_analyst)) -> dict:
    """按统一研究期比较两阶段预测，并按情景计算所选车型的电量需求。"""
    return compare_research(user, options)
