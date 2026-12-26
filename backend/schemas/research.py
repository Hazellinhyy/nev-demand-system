"""研究实验参数及输出。工作簿字段因来源与口径不同而保留原结构。"""

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from .market import MarketProvenance

MONTH = r"^20\d\d-(0[1-9]|1[0-2])$"


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    book: str = Field(pattern=r"^[a-f0-9]{64}$")
    release_id: Optional[int] = Field(default=None, ge=1)
    expected_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    expected_supplement: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    save: bool = False


class Rolling(Options):
    gate: float = Field(default=0.25, ge=0, le=1)


class Battery(Options):
    information_date: Optional[date] = None
    cutoff: Optional[str] = Field(default=None, pattern=MONTH)
    horizon: int = Field(default=6, ge=1, le=12)
    method: int = Field(default=3, ge=0, le=3)
    change: float = Field(default=0, ge=-100, le=200)


class Fetch(BaseModel):
    domain: Literal["industry", "battery", "structure"]
    month: str = Field(pattern=MONTH)
    url: str = Field(min_length=12, max_length=300)
    base_id: Optional[int] = Field(default=None, ge=1)


class Overview(BaseModel):
    books: list[dict]
    version: str
    version_key: str
    version_digest: str
    release_id: int | None
    releases: list[dict]
    supplement_count: int
    digest: str
    checked: str
    methods: list[str]


class Experiment(MarketProvenance):
    id: int | None
    vehicle: str
    algorithm: str
    energy_type: str
    parameters: dict
    as_of: str
    horizon: int
    train_start: str
    train_end: str
    test_start: str
    test_end: str
    metrics: dict
    series: list[dict]
    scores: list[dict]
    details: list[dict]
    later: list[dict]
    version: str
    version_key: str
    spec_revision: str
    protocol: str


class RollingResult(Experiment):
    reference: list[dict]
    events: list[dict]
    checks: list[dict]


class BatteryResult(Experiment):
    vehicles: list[dict]


class Release(BaseModel):
    id: int
    release_id: int
    message: str


class SyncResult(Release):
    inserted: bool


class CollectResult(Release):
    items: list[dict]
