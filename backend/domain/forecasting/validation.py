from __future__ import annotations

import numpy as np
import pandas as pd


def extract_last_contiguous_series(vehicle_df: pd.DataFrame) -> pd.Series:
    """只提取车型末段连续月份销量序列，缺月绝不补零。"""
    series = vehicle_df.groupby("month").sales.sum().sort_index()
    full_idx = pd.date_range(series.index.min(), series.index.max(), freq="MS")
    full = series.reindex(full_idx)
    gaps = np.flatnonzero(full.isna())
    return full.iloc[gaps[-1] + 1 if gaps.size else 0 :].astype(float)


def last_observation(series: pd.Series) -> pd.Timestamp:
    last = series.index.max()
    if not isinstance(last, pd.Timestamp) or pd.isna(last):
        raise ValueError("历史销量缺少有效观测月份")
    return last


def compute_time_scope(series: pd.Series, cutoff: pd.Timestamp) -> dict:
    """计算车型序列相对当前激活版本截止月的时间边界与外推可行性。"""
    last = last_observation(series)
    stale = last < cutoff
    current = pd.Timestamp.now(tz="Asia/Shanghai").strftime("%Y-%m")
    start = (last + pd.offsets.MonthBegin(1)).strftime("%Y-%m")
    desc = f"车系最后观测 {last:%Y-%m}，数据截至 {cutoff:%Y-%m}。"
    if stale:
        desc += "当前仅可做历史回测，末月缺失不能推断为零销量或停售。"
    elif start < current:
        desc += f"当前为 {current}，从 {start} 起的样本外推包含已过去的月份，请勿当作实时预测或实际销量。"
    else:
        desc += f"自 {start} 起按月外推。"
    return dict(
        mode="历史回测" if stale else "样本外推",
        stale=bool(stale),
        last_observation=last.strftime("%Y-%m"),
        as_of=cutoff.strftime("%Y-%m"),
        date_note=desc,
    )
