from __future__ import annotations

import hashlib
import json
import re
import sys
from typing import Optional

import pandas as pd
from fastapi import HTTPException

from ..audit import BASEHASH, filehash
from ..core.config import DATA, ROOT, SALES_FILE, SPECS_FILE
from ..core.version_context import ACTIVE
from ..energy import label, series_key as clean_name
from ..history_clean import baseline
from ..may_reconcile import OLD_NAMES

NEV_TYPES = {"纯电动", "插电式混合动力", "增程式", "氢燃料", "新能源（多种动力）"}
UNRESOLVED = {"未匹配", "多种能源/待核验", "未注明"}
SALES_COLUMNS = [
    "month",
    "rank",
    "vehicle",
    "sales",
    "maker",
    "price_range",
    "vehicle_id",
]

USING_TEACHER = SALES_FILE.exists() and filehash(SALES_FILE) == BASEHASH


def _main_attr(name: str, default):
    """优先读取 backend.main 上的同名状态属性，兼容 update_center 与 pytest monkeypatch。"""
    main_mod = sys.modules.get("backend.main")
    if main_mod is not None and hasattr(main_mod, name):
        return getattr(main_mod, name)
    return default


def parse_price(value: object) -> Optional[float]:
    if pd.isna(value):
        return None
    m = re.search(r"\d+(?:\.\d+)?", str(value).replace(",", ""))
    return float(m.group()) if m else None


def resolve_energy(items):
    values = set(items) - {"-", "", "未注明"}
    if not values:
        return "未注明"
    if len(values) == 1:
        return next(iter(values))
    return "新能源（多种动力）" if values <= NEV_TYPES else "多种能源/待核验"


def annotate(sales, specs, approved=()):
    specs_file = _main_attr("SPECS_FILE", SPECS_FILE)
    using_teacher = _main_attr("USING_TEACHER", USING_TEACHER)
    return label(
        sales,
        specs,
        approved,
        resolve_energy,
        specs_file == DATA / "autohome_vehicle_specs.csv",
        link_aliases=using_teacher,
    )


def load_data():
    sales_file = _main_attr("SALES_FILE", SALES_FILE)
    specs_file = _main_attr("SPECS_FILE", SPECS_FILE)
    using_teacher = _main_attr("USING_TEACHER", USING_TEACHER)

    if not sales_file.exists() or not specs_file.exists():
        raise RuntimeError(f"数据文件不存在：{sales_file} 或 {specs_file}")
    if specs_file == DATA / "autohome_vehicle_specs.csv":
        expected = json.loads(
            (ROOT / "evidence/full/facts.json").read_text(encoding="utf8")
        )["clean"]["sha256"]
        if hashlib.sha256(specs_file.read_bytes()).hexdigest() != expected:
            raise RuntimeError("分析主表摘要不匹配，请检查清洗文件")
    if using_teacher:
        sales = pd.DataFrame(baseline(), columns=SALES_COLUMNS)
    else:
        sales = pd.read_excel(
            sales_file, sheet_name="车型销量汇总", engine="openpyxl"
        )
        sales = sales.rename(
            columns={
                "年月": "month",
                "排名": "rank",
                "车型": "vehicle",
                "销量": "sales",
                "厂商": "maker",
                "售价（万元）": "price_range",
                "车型ID": "vehicle_id",
            }
        )
        sales = sales[
            [
                "month",
                "rank",
                "vehicle",
                "sales",
                "maker",
                "price_range",
                "vehicle_id",
            ]
        ].copy()
    sales["month"] = pd.to_datetime(
        sales["month"].astype(str), format="%Y-%m", errors="coerce"
    )
    sales["sales"] = pd.to_numeric(sales["sales"], errors="coerce")
    sales["rank"] = pd.to_numeric(sales["rank"], errors="coerce")
    sales = sales.dropna(subset=["month", "vehicle", "sales"]).reset_index(drop=True)
    sales["vehicle"] = sales["vehicle"].astype(str).str.strip()
    sales["maker"] = sales["maker"].fillna("未知厂商").astype(str).str.strip()
    sales["energy_type"] = "未匹配"

    usecols = [
        "车型",
        "厂商",
        "级别",
        "能源类型",
        "上市时间",
        "厂商指导价(元)",
        "NEDC纯电续航里程(km)",
    ]
    specs = pd.read_csv(
        specs_file,
        encoding="gb18030",
        dtype=str,
        usecols=lambda c: c in usecols,
        low_memory=False,
    )
    specs = specs.rename(
        columns={
            "车型": "spec_vehicle",
            "厂商": "spec_maker",
            "级别": "level",
            "能源类型": "energy_type",
            "上市时间": "launch_date",
            "厂商指导价(元)": "guide_price",
            "NEDC纯电续航里程(km)": "range_km",
        }
    )
    specs["base_name"] = specs["spec_vehicle"].map(clean_name)
    specs["spec_maker"] = specs["spec_maker"].fillna("").astype(str).str.strip()
    specs["energy_type"] = specs["energy_type"].fillna("未注明").astype(str).str.strip()
    sales = annotate(sales, specs)
    specs["price_numeric"] = specs["guide_price"].map(parse_price)
    specs["range_numeric"] = pd.to_numeric(specs["range_km"], errors="coerce")
    return sales, specs


RAW_SALES, SPECS = load_data()
EXTENDED = RAW_SALES
APPROVED_SPEC_COUNT = 0
SPEC_REV = ""


def get_raw_sales() -> pd.DataFrame:
    return _main_attr("RAW_SALES", RAW_SALES)


def get_extended_sales() -> pd.DataFrame:
    return _main_attr("EXTENDED", EXTENDED)


def get_specs_df() -> pd.DataFrame:
    return _main_attr("SPECS", SPECS)


def get_approved_spec_count() -> int:
    return int(_main_attr("APPROVED_SPEC_COUNT", APPROVED_SPEC_COUNT))


def get_spec_rev() -> str:
    return str(_main_attr("SPEC_REV", SPEC_REV))


def is_using_teacher() -> bool:
    return bool(_main_attr("USING_TEACHER", USING_TEACHER))


def view() -> pd.DataFrame:
    return get_extended_sales() if ACTIVE.get() == "extended" else get_raw_sales()


def query_name(name: str) -> str:
    # 10 月“魏牌 高山”与“魏牌 高山新能源”同时存在。新月份有精确同名行时优先使用原名。
    if is_using_teacher() and name in OLD_NAMES and not view().vehicle.eq(name).any():
        return OLD_NAMES[name]
    return name


def data_label() -> str:
    approved_count = get_approved_spec_count()
    spec_rev = get_spec_rev()
    tag = "自动更新版" if ACTIVE.get() == "extended" else "清洗主表"
    if ACTIVE.get() == "extended" and approved_count:
        tag += f" · 新增 {approved_count} 款 · 参数版本 {spec_rev}"
    if is_using_teacher():
        tag += " · 五月校正及历史核验 · 高值复核版"
    return tag + " · 截至 " + view().month.max().strftime("%Y-%m")


def month_text(series: pd.Series) -> list[str]:
    return series.dt.strftime("%Y-%m").tolist()


def filtered_sales(energy_type: Optional[str] = None) -> pd.DataFrame:
    sales_df = view()
    if not energy_type or energy_type == "全部能源类型":
        return sales_df
    if energy_type == "新能源汽车":
        return sales_df[sales_df["energy_type"].isin(NEV_TYPES)]
    return sales_df[sales_df["energy_type"].eq(energy_type)]


def get_versions() -> dict:
    raw_df = get_raw_sales()
    ext_df = get_extended_sales()
    return {
        "baseline": raw_df.month.max().strftime("%Y-%m"),
        "extended": ext_df.month.max().strftime("%Y-%m"),
        "approved_specs": get_approved_spec_count(),
        "spec_revision": get_spec_rev(),
    }


def get_health() -> dict:
    sales_df = view()
    specs_df = get_specs_df()
    approved_count = get_approved_spec_count()
    return {
        "status": "ok",
        "sales_rows": int(len(sales_df)),
        "spec_rows": int(len(specs_df))
        + (approved_count if ACTIVE.get() == "extended" else 0),
        "months": int(sales_df.month.nunique()),
    }


def get_filters() -> dict:
    sales_df = view()
    energies = sorted(
        x
        for x in sales_df.energy_type.dropna().unique().tolist()
        if x and x != "未匹配"
    )
    makers = sorted(sales_df.maker.dropna().unique().tolist())
    months = sorted(sales_df.month.dropna().unique())
    return {
        "energy_types": ["新能源汽车", "全部能源类型"]
        + energies
        + (["未匹配"] if sales_df.energy_type.eq("未匹配").any() else []),
        "makers": makers,
        "months": month_text(pd.Series(months)),
    }


def get_overview(energy_type: Optional[str] = None) -> dict:
    d = filtered_sales(energy_type)
    if d.empty:
        return {
            "total_sales": 0,
            "vehicle_count": 0,
            "maker_count": 0,
            "latest_month": None,
            "latest_sales": 0,
            "matched_rows": 0,
            "match_rate": 0,
            "energy_matched_ratio": 0,
            "month_count": 0,
            "version": data_label(),
            "spec_revision": get_spec_rev(),
            "source_digest": BASEHASH[:12],
        }
    latest = d.month.max()
    latest_sales = d[d.month.eq(latest)].sales.sum()
    match_rate = round(
        float((~d.energy_type.isin(UNRESOLVED)).mean() * 100), 2
    )
    return {
        "total_sales": int(d.sales.sum()),
        "vehicle_count": int(d.vehicle.nunique()),
        "maker_count": int(d.maker.nunique()),
        "latest_month": latest.strftime("%Y-%m"),
        "latest_sales": int(latest_sales),
        "matched_rows": int((~d.energy_type.isin(UNRESOLVED)).sum()),
        "match_rate": match_rate,
        "energy_matched_ratio": match_rate,
        "month_count": int(d.month.nunique()),
        "start_month": d.month.min().strftime("%Y-%m"),
        "end_month": latest.strftime("%Y-%m"),
        "version": data_label(),
        "spec_revision": get_spec_rev(),
        "source_digest": BASEHASH[:12],
    }


def get_monthly(energy_type: Optional[str] = None) -> dict:
    d = (
        filtered_sales(energy_type)
        .groupby("month", as_index=False)
        .sales.sum()
        .sort_values("month")
    )
    return {"labels": month_text(d.month), "values": [int(x) for x in d.sales]}


def get_top(
    month: Optional[str] = None,
    energy_type: Optional[str] = None,
    limit: int = 10,
) -> dict:
    d = filtered_sales(energy_type)
    if month:
        try:
            dt = pd.to_datetime(month + "-01")
            d = d[d.month.eq(dt)]
        except Exception:
            raise HTTPException(400, "月份格式应为 YYYY-MM")
    if d.empty:
        return {"month": month, "items": []}
    latest = d.month.max()
    g = (
        d[d.month.eq(latest)]
        .groupby(["vehicle", "maker", "energy_type"], as_index=False)
        .agg(
            sales=("sales", "sum"),
            price_range=(
                "price_range",
                lambda x: (
                    " / ".join(
                        dict.fromkeys(
                            p
                            for p in map(str, x.dropna())
                            if not re.fullmatch(
                                r"0+(?:\.0+)?(?:\s*-\s*0+(?:\.0+)?)?", p
                            )
                        )
                    )
                    or "暂无报价"
                ),
            ),
        )
        .sort_values("sales", ascending=False)
        .head(limit)
    )
    return {
        "month": latest.strftime("%Y-%m"),
        "items": [
            {
                "vehicle": r.vehicle,
                "maker": r.maker,
                "sales": int(r.sales),
                "energy_type": r.energy_type,
                "price_range": str(r.price_range) if pd.notna(r.price_range) else "—",
            }
            for r in g.itertuples()
        ],
    }


def get_vehicles(
    q: str = "",
    energy_type: Optional[str] = None,
    limit: int = 100,
) -> dict:
    d = filtered_sales(energy_type)
    d = (
        d.groupby(["vehicle", "maker", "energy_type", "month"], as_index=False)
        .sales.sum()
        .sort_values("month")
    )
    g = d.groupby(["vehicle", "maker", "energy_type"], as_index=False).agg(
        total_sales=("sales", "sum"),
        latest_month=("month", "max"),
        latest_sales=("sales", "last"),
    )
    using_teacher = is_using_teacher()
    if q:
        g = g[
            g.vehicle.str.contains(re.escape(q), case=False, na=False)
            | g.vehicle.isin(
                [
                    v
                    for k, v in OLD_NAMES.items()
                    if using_teacher and q.casefold() in k.casefold()
                ]
            )
            | g.maker.str.contains(re.escape(q), case=False, na=False)
        ]
    g = g.sort_values("total_sales", ascending=False).head(limit)
    return {
        "items": [
            {
                "vehicle": r.vehicle,
                "maker": r.maker,
                "energy_type": r.energy_type,
                "total_sales": int(r.total_sales),
                "latest_month": r.latest_month.strftime("%Y-%m"),
                "latest_sales": int(r.latest_sales),
            }
            for r in g.itertuples()
        ]
    }


def get_energy_distribution() -> dict:
    sales_df = view()
    d = sales_df.groupby("energy_type", as_index=False).agg(
        sales=("sales", "sum"), vehicles=("vehicle", "nunique")
    )
    d = d.sort_values("sales", ascending=False).head(12)
    return {
        "labels": d.energy_type.tolist(),
        "sales": [int(x) for x in d.sales],
        "vehicles": [int(x) for x in d.vehicles],
    }
