"""经销商试算输入与结果。月销量、库存、到货都以整数辆为单位。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

from .identifiers import RecordId

MAX_QUANTITY = 100_000_000
MONTH_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])$"


def _month(value: object) -> str:
    if (
        not isinstance(value, str)
        or not re.fullmatch(MONTH_PATTERN, value)
        or value.startswith("0000")
    ):
        raise ValueError("月份须为有效的 YYYY-MM，例如 2026-09")
    return value


def check_months(labels: Sequence[str]) -> None:
    if not 1 <= len(labels) <= 12:
        raise ValueError("试算须包含 1 至 12 个月")
    previous = None
    for label in labels:
        year, month = map(int, _month(label).split("-"))
        index = year * 12 + month
        if previous is not None and index != previous + 1:
            raise ValueError("月份须连续升序，不可重复、跳月或倒序")
        previous = index


def _quantity(value: object) -> int:
    if type(value) is not int or not 0 <= value <= MAX_QUANTITY:
        raise ValueError("库存、到货和需求须填写 0 至 1 亿之间的整数辆数")
    return value


Month = Annotated[str, Field(pattern=MONTH_PATTERN), BeforeValidator(_month)]
Quantity = Annotated[int, Field(ge=0, le=MAX_QUANTITY), BeforeValidator(_quantity)]
NonNegative = Annotated[int, Field(ge=0)]


class _InventoryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class InventoryMonth(_InventoryModel):
    month: Month
    incoming: Quantity
    demand: Quantity | None = None


class InventoryRequest(_InventoryModel):
    expected_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    opening_month: Month
    opening_stock: Quantity
    target_stock: Quantity
    lead_months: int = Field(ge=0, le=12)
    share_percent: float | None = Field(default=None, gt=0, le=100)
    months: list[InventoryMonth] = Field(min_length=1, max_length=12)

    @field_validator("lead_months", mode="before")
    @classmethod
    def valid_lead(cls, value: object) -> int:
        if type(value) is not int or not 0 <= value <= 12:
            raise ValueError("到货提前期须为 0 至 12 个月的整数")
        return value

    @field_validator("share_percent", mode="before")
    @classmethod
    def valid_share(cls, value: object) -> float | None:
        if value is None:
            return None
        if (type(value) is not float and type(value) is not int) or not 0 < value <= 100:
            raise ValueError("份额须为大于 0 且不超过 100 的百分数")
        share = Decimal(str(value))
        if share != share.quantize(Decimal("0.000001")):
            raise ValueError("份额最多保留六位小数")
        return float(share)

    @model_validator(mode="after")
    def complete_plan(self) -> InventoryRequest:
        check_months([row.month for row in self.months])
        if self.months[0].month != self.opening_month:
            raise ValueError("第一行月份须与期初库存月份一致")
        if self.share_percent is None and any(row.demand is None for row in self.months):
            raise ValueError("有月份未指定需求，请填写份额或逐月填写需求")
        return self


class InventoryRow(_InventoryModel):
    month: Month
    market_sales: Quantity
    demand: Quantity
    manual: bool
    incoming: Quantity
    shortage: Quantity
    opening: NonNegative
    additional: NonNegative
    order_month: Month | None
    unmet: Quantity
    closing: NonNegative


class InventoryResult(_InventoryModel):
    run_id: RecordId
    market_cutoff: Month
    current_month: Month
    version_changed: bool
    total_demand: NonNegative
    total_shortage: NonNegative
    total_additional: NonNegative
    total_unmet: NonNegative
    rows: list[InventoryRow] = Field(min_length=1, max_length=12)


class InventoryResponse(InventoryResult):
    market_version: str
    market_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    plan_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
