"""端侧问数只接收短问题和市场快照，调用者不能传入提示模板、地址或表格。"""

from pydantic import BaseModel, ConfigDict, Field


class MarketQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=180)
    version_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    energy_type: str = Field(default="新能源汽车", min_length=1, max_length=40)


class MarketAnswer(BaseModel):
    title: str
    answer: str
    model: str | None
    notice: str
    source: str
    columns: list[str]
    rows: list[list[str]]
    url: str | None
    version_digest: str
    follow_up: str | None
