"""汽车之家配置查询与教师列格式导出。"""

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from ...schemas.identifiers import MAX_RECORD_ID, RecordId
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
def show(idx: RecordId, user=ADMIN):
    return spec_center.page_detail(idx)


@router.get("/export")
def export(
    scope: str = "validated",
    idx: int = Query(0, ge=0, le=MAX_RECORD_ID),
    page_id: int = Query(0, ge=0, le=MAX_RECORD_ID),
    user=ADMIN,
):
    return Response(
        spec_center.export_specs(scope, idx or page_id),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="autohome_{scope}.csv"'},
    )
