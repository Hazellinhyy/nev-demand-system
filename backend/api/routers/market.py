from __future__ import annotations

import csv
import io
from typing import Literal, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from ...domain.teacher_schema import safe
from ...schemas.analysis import (
    Dimension,
    MarketOverviewResponse,
    RankingResponse,
    VehicleDetailResponse,
)
from ...schemas.assistant import MarketAnswer, MarketQuestion
from ...schemas.energy_review import EnergyReview, ReviewFilter
from ...schemas.freshness import FreshnessResponse
from ...schemas.market import (
    DataQualityResponse,
    EnergyDistributionResponse,
    FiltersResponse,
    IssueKind,
    IssuesResponse,
    MonthlySeriesResponse,
    OverviewResponse,
    TopVehiclesResponse,
    VehiclesListResponse,
    VersionManagement,
    VersionsResponse,
)
from ...services import market_analysis as analysis
from ...services.energy_review import energy_review, export_rows
from ...services.freshness import get_freshness
from ...services.market_assistant import ask_market
from ...services.market_service import (
    get_energy_distribution,
    get_filters,
    get_monthly,
    get_overview,
    get_top,
    get_vehicles,
    get_versions,
)
from ...services.quality_service import get_data_quality, get_quality_issues, get_version_management
from ..dependencies import require_admin, require_analyst

router = APIRouter(tags=["market"])


@router.get("/api/versions", response_model=VersionsResponse)
def versions():
    return get_versions()


@router.get("/api/filters", response_model=FiltersResponse)
def filters():
    return get_filters()


@router.get("/api/overview", response_model=OverviewResponse)
def overview(energy_type: Optional[str] = None):
    return get_overview(energy_type)


@router.get("/api/monthly", response_model=MonthlySeriesResponse)
def monthly(energy_type: Optional[str] = None):
    return get_monthly(energy_type)


@router.get("/api/top", response_model=TopVehiclesResponse)
def top(
    month: Optional[str] = None,
    energy_type: Optional[str] = None,
    limit: int = Query(10, ge=1, le=50),
):
    return get_top(month=month, energy_type=energy_type, limit=limit)


@router.get("/api/vehicles", response_model=VehiclesListResponse)
def vehicles(
    q: str = "",
    energy_type: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
    start: Optional[str] = Query(None, pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$"),
    end: Optional[str] = Query(None, pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$"),
    maker: Optional[str] = Query(None, max_length=120),
):
    return get_vehicles(
        q=q, energy_type=energy_type, limit=limit, start=start, end=end, maker=maker
    )


@router.get("/api/energy-distribution", response_model=EnergyDistributionResponse)
def energy_distribution():
    return get_energy_distribution()


@router.get("/api/market/freshness", response_model=FreshnessResponse)
def freshness():
    """只读全站公开数据进度，不返回操作人、文件名、任务详情或错误原文。"""
    return get_freshness()


@router.get("/api/market/overview", response_model=MarketOverviewResponse)
def market_overview(
    start: Optional[str] = Query(None, pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$"),
    end: Optional[str] = Query(None, pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$"),
    energy_type: Optional[str] = Query(None, max_length=40),
    maker: Optional[str] = Query(None, max_length=120),
    vehicle: Optional[str] = Query(None, max_length=100),
):
    """首页指标、趋势、能源结构与榜单共用同一份筛选结果。"""
    return analysis.overview(
        start=start, end=end, energy_type=energy_type, maker=maker, vehicle=vehicle
    )


@router.get("/api/market/vehicle", response_model=VehicleDetailResponse)
def market_vehicle(
    vehicle: str = Query(..., min_length=1, max_length=100),
    maker: str | None = Query(None, max_length=120),
    energy_type: str | None = Query(None, max_length=40),
    variant: str | None = Query(None, min_length=1, max_length=40),
    vehicle_id: str | None = Query(None, max_length=80),
    start: str | None = Query(None, pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$"),
    end: str | None = Query(None, pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$"),
    version_digest: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
):
    """只读历史销量。variant 定位榜单能源行，energy_type 决定参照市场。"""
    return analysis.vehicle_detail(
        vehicle=vehicle,
        maker=maker,
        energy_type=energy_type,
        variant=variant,
        vehicle_id=vehicle_id,
        start=start,
        end=end,
        version_digest=version_digest,
    )


@router.get("/api/market/ranking", response_model=RankingResponse)
def market_ranking(
    dim: Dimension = "vehicle",
    version_digest: Optional[str] = Query(None, pattern=r"^[a-f0-9]{64}$"),
    q: str = Query("", max_length=120),
    sort: str = Query("sales", max_length=20),
    order: Literal["asc", "desc"] = "desc",
    page: int = Query(1, ge=1, le=1_000_000),
    page_size: int = Query(10, ge=1, le=100),
    start: Optional[str] = Query(None, pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$"),
    end: Optional[str] = Query(None, pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$"),
    energy_type: Optional[str] = Query(None, max_length=40),
    maker: Optional[str] = Query(None, max_length=120),
    vehicle: Optional[str] = Query(None, max_length=100),
):
    return analysis.ranking(
        dim,
        version_digest=version_digest,
        q=q,
        sort=sort,
        order=order,
        page=page,
        page_size=page_size,
        start=start,
        end=end,
        energy_type=energy_type,
        maker=maker,
        vehicle=vehicle,
    )


@router.get("/api/market/export.csv")
def market_export(
    dim: Literal["monthly", "vehicle", "maker", "brand", "energy", "growth"] = "vehicle",
    comparison: Literal["yoy", "mom"] = "yoy",
    sample: Literal["all", "matched"] = "all",
    version_digest: Optional[str] = Query(None, pattern=r"^[a-f0-9]{64}$"),
    q: str = Query("", max_length=120),
    sort: str = Query("sales", max_length=20),
    order: Literal["asc", "desc"] = "desc",
    start: Optional[str] = Query(None, pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$"),
    end: Optional[str] = Query(None, pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$"),
    energy_type: Optional[str] = Query(None, max_length=40),
    maker: Optional[str] = Query(None, max_length=120),
    vehicle: Optional[str] = Query(None, max_length=100),
):
    """导出文件与页面表格使用相同筛选条件和排行口径。"""
    name, rows = analysis.export_table(
        dim,
        comparison=comparison,
        sample=sample,
        version_digest=version_digest,
        q=q,
        sort=sort,
        order=order,
        start=start,
        end=end,
        energy_type=energy_type,
        maker=maker,
        vehicle=vehicle,
    )
    return _csv_response(name, rows)


def _csv_response(name, rows):
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer, fieldnames=list(rows[0]) if rows else ["提示"], lineterminator="\n"
    )
    writer.writeheader()
    for row in rows or [{"提示": "当前筛选条件下没有销量记录"}]:
        writer.writerow({k: safe(v) if isinstance(v, str) else v for k, v in row.items()})
    quoted = quote(name + ".csv")
    return Response(
        content="\ufeff" + buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename=market-export.csv; filename*=UTF-8''{quoted}"
        },
    )


@router.get(
    "/api/data-quality/energy-review",
    response_model=EnergyReview,
    dependencies=[Depends(require_analyst)],
    responses={200: {"content": {"text/csv": {}}}},
)
def review_energy(
    version_digest: str = Query(..., pattern=r"^[a-f0-9]{64}$"),
    review_digest: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
    start: str | None = Query(None, pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$"),
    end: str | None = Query(None, pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$"),
    q: str = Query("", max_length=120),
    kind: ReviewFilter = "all",
    gap: str = Query("", max_length=32),
    sort: Literal["sales", "month", "vehicle"] = "sales",
    order: Literal["asc", "desc"] = "desc",
    page: int = Query(1, ge=1, le=1_000_000),
    page_size: int = Query(10, ge=1, le=100),
    fmt: Literal["json", "records.csv", "monthly.csv"] = "json",
):
    """只读试算。车系和时间限制全表，补证类别、待核验原因与排序仅作用于证据明细。"""
    result = energy_review(
        version_digest=version_digest,
        review_digest=review_digest,
        start=start,
        end=end,
        q=q,
        kind=kind,
        gap=gap,
        sort=sort,
        order=order,
        page=page,
        page_size=page_size,
        fmt=fmt,
    )
    if fmt == "json":
        return result
    return _csv_response(
        "能源补证试算_" + fmt[:-4], export_rows(result, fmt, q, start, end, kind, gap)
    )


@router.get("/api/data-quality", response_model=DataQualityResponse)
def data_quality():
    return get_data_quality()


@router.get(
    "/api/data-quality/issues",
    response_model=IssuesResponse,
    dependencies=[Depends(require_analyst)],
)
def quality_issues(
    version_digest: str = Query(..., pattern=r"^[a-f0-9]{64}$"),
    kind: IssueKind = "unclassified",
    month: str | None = Query(None, pattern=r"^\d{4}-(?:0[1-9]|1[0-2])$"),
    maker: str = Query("", max_length=120),
    q: str = Query("", max_length=120),
    page: int = Query(1, ge=1, le=1_000_000),
    page_size: int = Query(20, ge=1, le=100),
):
    return get_quality_issues(
        version_digest, kind, month, maker.strip(), q.strip(), page, page_size
    )


@router.get(
    "/api/admin/data-versions",
    response_model=VersionManagement,
    dependencies=[Depends(require_admin)],
)
def data_versions():
    return get_version_management()


@router.post("/api/market/ask", response_model=MarketAnswer)
def market_question(payload: MarketQuestion):
    """只读公开样本和月报，不接收调用者传入的角色、模型或工具。"""
    return ask_market(payload)
