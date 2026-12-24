from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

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
):
    return get_vehicles(q=q, energy_type=energy_type, limit=limit)


@router.get("/api/energy-distribution", response_model=EnergyDistributionResponse)
def energy_distribution():
    return get_energy_distribution()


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
    page: int = Query(1, ge=1),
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
