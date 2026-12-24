"""销量发布与质量诊断共享的计数口径。所有派生列保存在建模输入之外。"""

import pandas as pd

from .energy import KNOWN_ENERGY, NEV_TYPES

CORE_FIELDS = ["month", "rank", "vehicle", "sales", "maker", "price_range"]
SALES_COLUMNS = [*CORE_FIELDS, "vehicle_id"]
REASONS = {
    "early": "记录月份早于已有证据",
    "no_evidence": "缺少车系、厂商或时间依据",
    "multiple": "存在多种动力，需核验",
    "unknown": "未注明或未知类别",
    "unspecified": "原因未细分",
}


def percent(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator * 100, 2) if denominator else None


def energy_text(values: pd.Series) -> pd.Series:
    return values.fillna("").astype(str).str.strip()


def energy_flags(values: pd.Series) -> pd.DataFrame:
    energy = energy_text(values)
    flags = pd.DataFrame(
        {
            "matched": energy.isin(KNOWN_ENERGY),
            "unmatched": energy.eq("未匹配"),
            "pending": energy.eq("多种能源/待核验"),
        }
    )
    flags["unknown"] = ~flags.any(axis=1)
    flags["nev"] = energy.isin(NEV_TYPES)
    return flags


def field_gaps(frame: pd.DataFrame) -> pd.DataFrame:
    return frame[CORE_FIELDS].replace(r"^\s*$", pd.NA, regex=True).isna()


def parse_sales(frame: pd.DataFrame) -> pd.DataFrame:
    return frame.assign(
        month=pd.to_datetime(frame["month"].astype(str), format="%Y-%m", errors="coerce"),
        sales=pd.to_numeric(frame["sales"], errors="coerce"),
        rank=pd.to_numeric(frame["rank"], errors="coerce"),
    )


def import_stage(
    name: str,
    source: str,
    raw: pd.DataFrame,
    output_rows: int,
    *,
    parsed: pd.DataFrame | None = None,
    maker_filled_rows: int = 0,
) -> dict:
    """按入口分别核对。失败原因可重叠，实际剔除量只计一次。"""
    missing = field_gaps(raw)
    if parsed is None:
        parsed = parse_sales(raw)
    return {
        "name": name,
        "source": source,
        "input_rows": len(raw),
        "output_rows": output_rows,
        "dropped_rows": len(raw) - output_rows,
        "missing_by_field": missing.sum().to_dict(),
        "invalid_month_rows": int(parsed.month.isna().sum()),
        "invalid_sales_rows": int(parsed.sales.isna().sum()),
        "invalid_vehicle_rows": int(missing.vehicle.sum()),
        "maker_filled_rows": maker_filled_rows,
    }
