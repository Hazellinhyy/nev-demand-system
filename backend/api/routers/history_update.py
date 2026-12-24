"""管理员历史核验查询与下载。"""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from ...domain.clean_specs import CLEAN
from ...core.config import get_specs_file
from ...services.history_service import download_path, history_overview
from ..dependencies import require_admin

ROUTE = "/api/update-center/history"
router = APIRouter(prefix=ROUTE)
ADMIN = Depends(require_admin)


@router.get("")
def overview(user=ADMIN):
    return history_overview()


@router.get("/clean")
def clean_download(user=ADMIN):
    return FileResponse(
        get_specs_file(), filename=CLEAN, media_type="application/octet-stream"
    )


@router.get("/file/{idx}")
def download(idx: int, user=ADMIN):
    try:
        path = download_path(idx)
    except IndexError as exc:
        raise HTTPException(404, str(exc)) from exc
    media_type = (
        None if path.suffix == ".html" or path.name == CLEAN else "application/octet-stream"
    )
    return FileResponse(path, filename=path.name, media_type=media_type)
