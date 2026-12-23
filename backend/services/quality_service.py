from __future__ import annotations

from ..core.version_context import ACTIVE
from .market_service import (
    UNRESOLVED,
    get_approved_spec_count,
    get_specs_df,
    view,
)


def get_data_quality() -> dict:
    sales_df = view()
    specs_df = get_specs_df()
    approved_count = get_approved_spec_count()
    return {
        "sales_rows": int(len(sales_df)),
        "sales_months": int(sales_df.month.nunique()),
        "sales_start": sales_df.month.min().strftime("%Y-%m"),
        "sales_end": sales_df.month.max().strftime("%Y-%m"),
        "sales_vehicles": int(sales_df.vehicle.nunique()),
        "sales_makers": int(sales_df.maker.nunique()),
        "spec_rows": int(len(specs_df))
        + (approved_count if ACTIVE.get() == "extended" else 0),
        "spec_columns_loaded": 7,
        "energy_matched_rows": int((~sales_df.energy_type.isin(UNRESOLVED)).sum()),
        "multi_rank_groups": int(
            (sales_df.groupby(["vehicle", "maker", "month"]).size() > 1).sum()
        ),
        "energy_match_rate": round(
            float((~sales_df.energy_type.isin(UNRESOLVED)).mean() * 100), 2
        ),
        "energy_types": sales_df.energy_type.value_counts().head(15).to_dict(),
        "warnings": [
            "同时核对车系、厂商和月份。缺少上市时间时可依据历史存档月判定动力，未匹配记录不推断。",
            "按车型取最近连续月份建模，缺月不补零。新能源计数限于参数表可归类的样本。",
            "油电并存的车系单列待核验。历史同销量缺项已按月核对，同月同厂商的不同编号分列。排名为清洗后的顺序。",
        ],
    }
