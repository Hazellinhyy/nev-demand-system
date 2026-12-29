from __future__ import annotations

import re
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..collection.oweidata import CST

ARTICLE = re.compile(r"https://www\.nea\.gov\.cn/(20[0-9]{6})/[0-9a-f]{32}/c\.html")


class ChargingMonth(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    month: str = Field(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$")
    published: str = Field(pattern=r"^20[0-9]{2}-[0-9]{2}-[0-9]{2}$")
    url: str
    total: float = Field(gt=0)
    public: float = Field(gt=0)
    private: float = Field(gt=0)

    @model_validator(mode="after")
    def consistent(self) -> ChargingMonth:
        stamp = date.fromisoformat(self.published)
        article = ARTICLE.fullmatch(self.url)
        if not article or article[1] != stamp.strftime("%Y%m%d"):
            raise ValueError("原文链接不在国家能源局或与发布日期不一致")
        if self.published[:7] <= self.month or stamp > datetime.now(CST).date():
            raise ValueError("发布日期与已结束的统计月份不符")
        # 总量与分项独立四舍五入到 0.1 万枪。
        if abs(self.total - self.public - self.private) > 0.100001:
            raise ValueError("充电设施分项与总数不符")
        return self


CheckStatus = Literal["idle", "checking", "pending", "updated", "current", "error"]


class ChargingStatus(BaseModel):
    checked_at: str | None
    status: CheckStatus
    items: list[ChargingMonth]


class SalesStatus(BaseModel):
    checked_at: str | None
    status: CheckStatus | Literal["unpublished"]
    month: str | None
    target: str | None


class FreshnessResponse(BaseModel):
    enabled: bool
    hours: int
    mode: Literal["auto", "online", "offline"]
    next_check: str | None
    sales: SalesStatus
    charging: ChargingStatus
