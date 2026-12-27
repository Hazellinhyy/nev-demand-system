"""SQLite 表主键的统一输入范围。历史文件清单使用的索引不属于此类型。"""

from typing import Annotated

from pydantic import Field

MAX_RECORD_ID = 2**63 - 1
RecordId = Annotated[int, Field(ge=1, le=MAX_RECORD_ID)]
