"""汽车之家配置查询与教师列格式导出。"""

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from ...services import spec_service as spec_center
from ..dependencies import require_admin

router = APIRouter(prefix="/api/update-center/autohome")
ADMIN = Depends(require_admin)


@router.get("/search")
def find(q: str = "", user=ADMIN):
    return spec_center.search_catalog(q)


@router.get("/summary")
def autohome_summary_paged(
    q: str = "",
    status: str = "",
    page: int = 1,
    size: int = 12,
    user=ADMIN,
):
    return spec_center.paged_summary(q, status, page, size)


@router.get("/pages/{idx}")
def show(idx: int, user=ADMIN):
    return spec_center.page_detail(idx)


@router.get("/export")
def export(
    scope: str = "validated",
    idx: int = 0,
    page_id: int = 0,
    user=ADMIN,
):
    return Response(
        spec_center.export_specs(scope, idx or page_id),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="autohome_{scope}.csv"'},
    )
