from typing import Literal

from pydantic import BaseModel

ReviewKind = Literal["direct", "alias", "group", "pending"]
ReviewFilter = Literal["all", "direct", "alias", "group", "pending"]


class ReviewTotals(BaseModel):
    rows: int
    sales: int
    matched: int
    direct: int
    alias: int
    group: int
    pending: int
    nev_sales: int
    direct_nev_sales: int
    alias_nev_sales: int
    matched_rate: float | None
    direct_rate: float | None
    alias_rate: float | None
    direction_rate: float | None


class ReviewMonth(ReviewTotals):
    month: str


class ReviewRow(BaseModel):
    month: str
    vehicle: str
    maker: str
    vehicle_id: str
    rank: int
    sales: int
    energy_type: str
    kind: ReviewKind
    proposed: str | None
    evidence: str
    gap: str
    trace: str


class ReviewGap(BaseModel):
    key: str
    label: str
    rows: int
    sales: int


class EnergyReview(BaseModel):
    version_key: str
    version_digest: str
    review_digest: str
    sources: dict[str, str]
    summary: ReviewTotals
    gaps: list[ReviewGap]
    monthly: list[ReviewMonth]
    total: int
    page: int
    page_size: int
    items: list[ReviewRow]
