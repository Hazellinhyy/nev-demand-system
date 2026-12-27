from __future__ import annotations

from fastapi import APIRouter, Depends, File, UploadFile

from ...core.config import MAX_UPLOAD_BYTES
from ...schemas.datasets import (
    DatasetDeleteResponse,
    DatasetDetailResponse,
    DatasetReviewResponse,
    DatasetsListResponse,
    DatasetUploadResponse,
)
from ...schemas.identifiers import RecordId
from ...services.dataset_service import (
    delete_dataset_item,
    get_dataset_detail,
    get_datasets_list,
    review_dataset_item,
    upload_dataset_file,
)
from ..dependencies import require_admin, require_analyst

router = APIRouter(tags=["datasets"])


@router.get("/api/datasets", response_model=DatasetsListResponse)
def list_datasets(user=Depends(require_analyst)):
    return get_datasets_list(user)


@router.get("/api/datasets/{dataset_id}", response_model=DatasetDetailResponse)
def dataset_detail(dataset_id: RecordId, user=Depends(require_analyst)):
    return get_dataset_detail(dataset_id, user)


@router.post("/api/datasets/upload", response_model=DatasetUploadResponse)
# 普通同步路由由 FastAPI 在线程池调用，文件解析和数据库等待均不阻塞事件循环。
def upload_dataset(file: UploadFile = File(...), user=Depends(require_analyst)):
    return upload_dataset_file(file.filename or "", file.file.read(MAX_UPLOAD_BYTES + 1), user)


@router.patch(
    "/api/admin/datasets/{dataset_id}/review",
    response_model=DatasetReviewResponse,
)
def review_dataset(dataset_id: RecordId, payload: dict, user=Depends(require_admin)):
    return review_dataset_item(dataset_id, payload, user)


@router.delete("/api/datasets/{dataset_id}", response_model=DatasetDeleteResponse)
def delete_dataset(
    dataset_id: RecordId, expected_reviewed_at: str | None = None, user=Depends(require_admin)
):
    return delete_dataset_item(dataset_id, user, expected_reviewed_at)
