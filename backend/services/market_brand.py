"""使用随包核验目录标注品牌。销量表的车型编号和汽车之家目录编号不是同一套编号。"""

from __future__ import annotations

import json
from collections import defaultdict
from functools import lru_cache

import pandas as pd
from fastapi import HTTPException

from ..domain.param_data import catalog_map
from ..domain.teacher_schema import BASE_DIR, EMPTY, key

UNKNOWN_BRAND = "未识别"
BRAND_DEFINITION = "汽车之家车系目录按车系名与厂商匹配，缺少唯一品牌依据的销量归入未识别"


@lru_cache(maxsize=1)
def _brand_index() -> dict[tuple[str, str], str]:
    # 和在售配置入库复用同一套逐页 SHA256 校验。在线目录变化不追溯修改历史分析。
    try:
        parts = json.loads((BASE_DIR / "catalogue.json").read_text(encoding="utf-8"))
        if not catalog_map(parts):
            raise ValueError("目录为空")
        brands = defaultdict(set)
        for part in parts:
            for _, name, brand, maker, _ in part["rows"]:
                if any(value.strip() in EMPTY for value in (name, maker, brand)):
                    continue
                brands[key(name), key(maker)].add(brand.strip())
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        raise HTTPException(503, "车系目录缺失或校验失败，请核对随包的汽车之家目录。") from exc
    return {pair: next(iter(names)) for pair, names in brands.items() if len(names) == 1}


def brand_name(vehicle: str, maker: str) -> str:
    return _brand_index().get((key(vehicle), key(maker)), UNKNOWN_BRAND)


def with_brands(frame: pd.DataFrame) -> pd.DataFrame:
    pairs = frame[["vehicle", "maker"]].drop_duplicates()
    pairs["brand"] = [brand_name(name, maker) for name, maker in zip(pairs.vehicle, pairs.maker)]
    return frame.merge(pairs, on=["vehicle", "maker"], how="left", validate="many_to_one")
