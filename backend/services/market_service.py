from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from typing import Optional

import pandas as pd
from fastapi import HTTPException

from ..core.config import DATA, ROOT, get_sales_file, get_specs_file, is_showcase
from ..core.files import cached_sha256
from ..core.version_context import is_extended_version
from ..domain.energy import KNOWN_ENERGY as KNOWN_ENERGY
from ..domain.energy import NEV_TYPES, label
from ..domain.energy import series_key as clean_name
from ..domain.history_clean import baseline_import
from ..domain.market_metrics import energy_totals, monthly_sales
from ..domain.may_reconcile import OLD_NAMES
from ..domain.sales_quality import (
    SALES_COLUMNS,
    coverage_counts,
    energy_flags,
    energy_text,
    import_stage,
    parse_sales,
    percent,
)
from ..domain.teacher_schema import key
from ..verification.audit import BASEHASH

# 原件与表在同一次加载时绑定。运行中若原文件被替换，已发布视图仍引用加载时的摘要。
SALES_PATH, SPECS_PATH = get_sales_file(), get_specs_file()
SALES_DIGEST, SPECS_DIGEST = cached_sha256(SALES_PATH), cached_sha256(SPECS_PATH)
USING_TEACHER = SALES_DIGEST == BASEHASH


def specs_origin() -> str:
    # 内置配置在加载时核对来源摘要，外部导入不能继承其来源。
    if SPECS_PATH == DATA / "autohome_vehicle_specs.csv":
        return "汽车之家配置资料"
    return "导入的配置资料"


def vehicle_code(value: str | int | float | None) -> str:
    """同一表可能同时出现 Excel 数值编号、字符串编号和网页空编号。"""
    raw = "" if bool(pd.isna(value)) else str(value).strip()
    code = re.sub(r"^([0-9]+)\.0+$", r"\1", raw)
    return "" if code in {"0", "-", "—"} else code


def parse_price(value: str | int | float | None) -> Optional[float]:
    if bool(pd.isna(value)):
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


def annotate(sales, specs, approved=(), *, reasons=None):
    return label(
        sales,
        specs,
        approved,
        resolve_energy,
        SPECS_PATH == DATA / "autohome_vehicle_specs.csv",
        link_aliases=USING_TEACHER,
        reasons=reasons,
    )


def load_data():
    sales_file, specs_file = SALES_PATH, SPECS_PATH

    if not sales_file.exists() or not specs_file.exists():
        raise RuntimeError(f"数据文件不存在：{sales_file} 或 {specs_file}")
    if (
        sales_file.resolve() == (DATA / "monthly_vehicle_sales.xlsx").resolve()
        and not USING_TEACHER
    ):
        raise RuntimeError("基准销量文件未通过完整性校验")
    if specs_file == DATA / "autohome_vehicle_specs.csv":
        expected = json.loads((ROOT / "evidence/full/facts.json").read_text(encoding="utf8"))[
            "clean"
        ]["sha256"]
        if SPECS_DIGEST != expected:
            raise RuntimeError("分析主表摘要不匹配，请检查清洗文件")
    stage = None
    if USING_TEACHER:
        rows, stage = baseline_import()
        sales = pd.DataFrame.from_records(rows, columns=SALES_COLUMNS)
    else:
        sales = pd.read_excel(sales_file, sheet_name="车型销量汇总", engine="openpyxl")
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
        sales = sales.loc[:, SALES_COLUMNS].copy()
    parsed = parse_sales(sales)
    retained = parsed.dropna(subset=["month", "vehicle", "sales"]).reset_index(drop=True)
    if stage is None:
        stage = import_stage(
            "自定义数据集 · 原始记录",
            "导入的车型月度销量汇总",
            sales,
            len(retained),
            parsed=parsed,
            maker_filled_rows=int(retained.maker.isna().sum()),
        )
    sales = retained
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
    reasons = []
    sales = annotate(sales, specs, reasons=reasons)
    specs["price_numeric"] = specs["guide_price"].map(parse_price)
    specs["range_numeric"] = pd.to_numeric(specs["range_km"], errors="coerce")
    if cached_sha256(sales_file) != SALES_DIGEST or cached_sha256(specs_file) != SPECS_DIGEST:
        raise RuntimeError("加载期间原始文件发生变化，请重新启动")
    return sales, specs, tuple(reasons), stage


RAW_SALES, SPECS, BASE_REASONS, BASE_IMPORT = load_data()


@dataclass(frozen=True, eq=False)
class MarketSnapshot:
    """发布后只读。销量、动力依据和来源信息随同一个引用一起切换。"""

    sales: pd.DataFrame
    version_key: str
    approved_specs: int
    spec_revision: str
    version_digest: str
    spec_digest: str | None
    published_snapshots: tuple[tuple[str, str], ...]
    cutoff: pd.Timestamp
    added_months: tuple[str, ...]
    reasons: tuple[str | None, ...]
    imports: tuple[dict, ...]
    updated_at: str | None

    @property
    def label(self) -> str:
        return "最新发布版本" if self.version_key == "extended" else "基准数据集"

    def metadata(self) -> dict:
        return {
            "version": self.label,
            "spec_revision": self.spec_revision,
            "source_digest": SALES_DIGEST[:12],
            "base_file_digest": SALES_DIGEST,
            "specs_file_digest": SPECS_DIGEST,
            "version_key": self.version_key,
            "version_digest": self.version_digest,
            "spec_digest": self.spec_digest,
            "published_snapshots": dict(self.published_snapshots),
        }


def _snapshot(
    sales: pd.DataFrame,
    version: str,
    count: int = 0,
    spec_digest: str | None = None,
    snapshots: tuple[tuple[str, str], ...] = (),
    *,
    reasons: tuple[str | None, ...] = (),
    imports: tuple[dict, ...] = (),
    updated_at: str | None = None,
) -> MarketSnapshot:
    # 仅在发布时计算。原件、完整参数指纹和实际参与建模的销量及能源判定共同标识来源。
    identity = [version, SALES_DIGEST, SPECS_DIGEST, count, spec_digest, snapshots]
    digest = sha256(json.dumps(identity, separators=(",", ":")).encode())
    content = sales.to_json(orient="split", index=False, date_format="iso", force_ascii=False)
    if content is None:
        raise ValueError("无法序列化销量快照")
    digest.update(content.encode())
    additions = sorted(set(sales.month.unique()) - set(RAW_SALES.month.unique()))
    if sales is RAW_SALES:
        reasons, imports = BASE_REASONS, (BASE_IMPORT,)
    if reasons and len(reasons) != len(sales):
        raise ValueError("能源原因与销量行未对齐")
    return MarketSnapshot(
        sales=sales,
        reasons=reasons,
        imports=imports,
        updated_at=updated_at,
        version_key=version,
        approved_specs=count,
        spec_revision=spec_digest[:10] if spec_digest else "baseline",
        version_digest=digest.hexdigest(),
        spec_digest=spec_digest,
        published_snapshots=snapshots,
        cutoff=sales.month.max(),
        added_months=tuple(str(m)[:7] for m in additions),
    )


BASELINE = _snapshot(RAW_SALES, "baseline")
EXTENDED = _snapshot(RAW_SALES, "extended")


def publish_extended(
    sales: pd.DataFrame,
    count: int,
    spec_digest: str | None,
    snapshots: tuple[tuple[str, str], ...] = (),
    *,
    reasons: tuple[str | None, ...] = (),
    imports: tuple[dict, ...] = (),
    updated_at: str | None = None,
) -> None:
    global EXTENDED
    EXTENDED = _snapshot(
        sales,
        "extended",
        count,
        spec_digest,
        snapshots,
        reasons=reasons,
        imports=imports,
        updated_at=updated_at,
    )


def current_snapshot() -> MarketSnapshot:
    return EXTENDED if is_extended_version() else BASELINE


def get_raw_sales() -> pd.DataFrame:
    return RAW_SALES


def get_extended_sales() -> pd.DataFrame:
    return EXTENDED.sales


def get_specs_df() -> pd.DataFrame:
    return SPECS


def get_approved_spec_count() -> int:
    return EXTENDED.approved_specs


def is_using_teacher() -> bool:
    return USING_TEACHER


def view() -> pd.DataFrame:
    return current_snapshot().sales


def query_name(name: str, sales: pd.DataFrame) -> str:
    # 10 月“魏牌 高山”与“魏牌 高山新能源”同时存在。新月份有精确同名行时优先使用原名。
    if is_using_teacher() and name in OLD_NAMES and not sales.vehicle.eq(name).any():
        return OLD_NAMES[name]
    return name


def data_label() -> str:
    return current_snapshot().label


def month_text(series: pd.Series) -> list[str]:
    return series.dt.strftime("%Y-%m").tolist()


def filtered_sales(
    energy_type: Optional[str] = None, snapshot: MarketSnapshot | None = None
) -> pd.DataFrame:
    sales_df = (snapshot or current_snapshot()).sales
    if not energy_type or energy_type == "全部能源类型":
        return sales_df
    energy = energy_text(sales_df.energy_type)
    if energy_type == "新能源汽车":
        return sales_df.loc[energy.isin(NEV_TYPES)]
    return sales_df.loc[energy.eq(energy_type)]


def get_versions() -> dict:
    extended = EXTENDED
    return {
        "showcase": is_showcase(),
        "baseline": BASELINE.cutoff.strftime("%Y-%m") if not BASELINE.sales.empty else None,
        "extended": extended.cutoff.strftime("%Y-%m") if not extended.sales.empty else None,
        "baseline_digest": BASELINE.version_digest,
        "extended_digest": extended.version_digest,
        "baseline_specs": len(SPECS),
        "approved_specs": extended.approved_specs,
        "spec_revision": extended.spec_revision,
    }


def get_health() -> dict:
    snapshot = current_snapshot()
    return {
        "status": "ok",
        "sales_rows": int(len(snapshot.sales)),
        "spec_rows": len(SPECS) + snapshot.approved_specs,
        "months": int(snapshot.sales.month.nunique()),
    }


def get_filters() -> dict:
    snapshot = current_snapshot()
    sales_df = snapshot.sales
    energies = sorted(
        x for x in sales_df.energy_type.dropna().unique().tolist() if x and x != "未匹配"
    )
    makers = sorted(sales_df.maker.dropna().unique().tolist())
    months = sorted(sales_df.month.dropna().unique())
    return {
        "version_key": snapshot.version_key,
        "version_digest": snapshot.version_digest,
        "energy_types": ["新能源汽车", "全部能源类型"]
        + energies
        + (["未匹配"] if sales_df.energy_type.eq("未匹配").any() else []),
        "makers": makers,
        "months": month_text(pd.Series(months, dtype="datetime64[ns]")),
    }


def get_overview(
    energy_type: Optional[str] = None, *, snapshot: MarketSnapshot | None = None
) -> dict:
    snapshot = snapshot or current_snapshot()
    d = filtered_sales(energy_type, snapshot)
    all_rows = len(snapshot.sales)
    totals = coverage_counts(energy_flags(snapshot.sales.energy_type), snapshot.sales.sales)
    all_matched = totals["matched_rows"]
    scoped_matched = (
        int(energy_flags(d.energy_type).matched.sum()) if d is not snapshot.sales else all_matched
    )
    match_rate = percent(scoped_matched, len(d))
    latest = d.month.max()
    latest_sales = d.loc[d.month.eq(latest)].sales.sum()
    return {
        "scope_rows": len(d),
        "all_sales_rows": all_rows,
        "all_energy_matched_rows": all_matched,
        "all_energy_match_rate": totals["match_rate"],
        "all_sales_start": snapshot.sales.month.min().strftime("%Y-%m") if all_rows else None,
        "all_sales_end": snapshot.cutoff.strftime("%Y-%m") if all_rows else None,
        "spec_rows": len(SPECS) + snapshot.approved_specs,
        "all_sales_volume": totals["total_sales"],
        "all_energy_matched_sales": totals["matched_sales"],
        "all_energy_weighted_rate": totals["weighted_rate"],
        "nev_rows": totals["nev_rows"],
        "energy_unmatched_rows": totals["unmatched_rows"],
        "pending_verify_rows": totals["pending_rows"],
        "energy_unknown_rows": totals["unknown_rows"],
        "total_sales": int(d.sales.sum()),
        "vehicle_count": int(d.vehicle.nunique()),
        "maker_count": int(d.maker.nunique()),
        "latest_month": latest.strftime("%Y-%m") if len(d) else None,
        "latest_sales": int(latest_sales),
        "matched_rows": scoped_matched,
        "match_rate": match_rate,
        "energy_matched_ratio": match_rate,
        "month_count": int(d.month.nunique()),
        "start_month": d.month.min().strftime("%Y-%m") if len(d) else None,
        "end_month": latest.strftime("%Y-%m") if len(d) else None,
        **snapshot.metadata(),
    }


def vehicle_identity(rows: pd.DataFrame) -> tuple[set[str], pd.Series]:
    """与预测入口使用同一个身份约束，不允许不同编号、厂商或同月多行合并。"""
    duplicates = rows.loc[rows.duplicated(["vehicle", "month"]), "vehicle"]
    # 一次查询内，跨月重复的厂商名和编号只做一次正则标准化。不同类型的原值独立处理。
    maker_key = lru_cache(maxsize=512, typed=True)(key)
    code_key = lru_cache(maxsize=4096, typed=True)(vehicle_code)
    makers = rows.maker.map(maker_key).groupby(rows.vehicle).nunique()
    code = rows.vehicle_id.map(code_key)
    counts = code.replace("", None).groupby(rows.vehicle).nunique()
    names = set(duplicates) | set(makers[makers > 1].index) | set(counts[counts > 1].index)
    # 有歧义的名称按实际编号分列，空号单列，不推测归属。原本唯一且部分月份缺号的序列不拆分。
    return names, code.where(rows.vehicle.isin(names), "")


def get_monthly(energy_type: Optional[str] = None) -> dict:
    d = monthly_sales(filtered_sales(energy_type))
    return {"labels": month_text(d.month), "values": [int(x) for x in d.sales]}


def get_top(
    month: Optional[str] = None,
    energy_type: Optional[str] = None,
    limit: int = 10,
) -> dict:
    scope = filtered_sales(energy_type)
    d = scope
    if month:
        try:
            dt = pd.to_datetime(month + "-01")
            d = d.loc[d.month.eq(dt)]
        except Exception:
            raise HTTPException(400, "月份格式应为 YYYY-MM")
    if d.empty:
        return {"month": month, "items": []}
    latest = d.month.max()
    scope = scope.loc[scope.vehicle.isin(d.loc[d.month.eq(latest), "vehicle"])]
    ambiguous, codes = vehicle_identity(scope)
    g = (
        scope.assign(code=codes)
        .loc[scope.month.eq(latest)]
        .groupby(["vehicle", "maker", "energy_type", "code"], as_index=False)
        .agg(
            sales=("sales", "sum"),
            price_range=(
                "price_range",
                lambda x: (
                    " / ".join(
                        dict.fromkeys(
                            p
                            for p in map(str, x.dropna())
                            if not re.fullmatch(r"0+(?:\.0+)?(?:\s*-\s*0+(?:\.0+)?)?", p)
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
                "vehicle": vehicle,
                "ambiguous": vehicle in ambiguous,
                "vehicle_id": code or None,
                "maker": maker,
                "sales": int(sales),
                "energy_type": energy,
                "price_range": str(price) if pd.notna(price) else "—",
            }
            for vehicle, maker, energy, code, sales, price in g.itertuples(index=False, name=None)
        ],
    }


def _month(value: Optional[str], label: str) -> Optional[pd.Timestamp]:
    if not value:
        return None
    try:
        month = pd.Timestamp(value + "-01")
        if not isinstance(month, pd.Timestamp):
            raise ValueError
        return month
    except ValueError:
        raise HTTPException(400, f"{label}格式应为 YYYY-MM") from None


def _market_vehicle(name: str, sales: pd.DataFrame) -> str:
    """候选检索允许大小写和空格差异，应用筛选只接受唯一完整名称。"""
    resolved = query_name(name.strip(), sales)
    if sales.vehicle.eq(resolved).any():
        return resolved
    name_key = key(resolved)
    matches = [v for v in sales.vehicle.unique() if key(v) == name_key]
    if not matches and is_using_teacher():
        matches = list({v for old, v in OLD_NAMES.items() if key(old) == name_key})
    # 用全版本核对唯一性，不能借助缩短查询区间默选一个相近的车系。
    if len(matches) > 1:
        raise HTTPException(409, "存在多个拼写相近的车系，请从候选列表选择准确名称。")
    return matches[0] if matches else resolved


def matching_aliases(keyword: str) -> set[str]:
    """候选检索与排行搜索共用已核验的历史别名。"""
    if not keyword or not is_using_teacher():
        return set()
    return {v for old, v in OLD_NAMES.items() if keyword in key(old)}


def scoped_rows(
    start: Optional[str] = None,
    end: Optional[str] = None,
    energy_type: Optional[str] = None,
    maker: Optional[str] = None,
    vehicle: Optional[str] = None,
    snapshot: MarketSnapshot | None = None,
    *,
    identify: bool = False,
) -> pd.DataFrame:
    """时间、能源、厂商、车型四个条件依次收窄，空结果由调用方按“暂无数据”处理。"""
    snapshot = snapshot or current_snapshot()
    history = d = filtered_sales(energy_type, snapshot)
    low, high = _month(start, "起始月份"), _month(end, "结束月份")
    if low and high and low > high:
        raise HTTPException(400, "起始月份不能晚于结束月份")
    if low is not None:
        d = d.loc[d.month >= low]
    if high is not None:
        d = d.loc[d.month <= high]
    if maker:
        d = d.loc[d.maker.eq(maker)]
    if vehicle:
        d = d.loc[d.vehicle.eq(_market_vehicle(vehicle, snapshot.sales))]
    if identify:
        # 预测入口只接收能源类型与名称。缩短月份、限定厂商不能消除全历史中的同名冲突。
        if d is not history:
            history = history.loc[history.vehicle.isin(d.vehicle.unique())]
        ambiguous, codes = vehicle_identity(history)
        d = d.assign(code=codes, ambiguous=d.vehicle.isin(ambiguous))
    return d


def get_vehicles(
    q: str = "",
    energy_type: Optional[str] = None,
    limit: int = 100,
    *,
    start: Optional[str] = None,
    end: Optional[str] = None,
    maker: Optional[str] = None,
) -> dict:
    d = scoped_rows(start, end, energy_type, maker, identify=True)
    ambiguous = set(d.loc[d.ambiguous, "vehicle"])
    d = (
        d.groupby(["vehicle", "maker", "energy_type", "code", "month"])["sales"]
        .sum()
        .reset_index()
        .sort_values("month")
    )
    g = d.groupby(["vehicle", "maker", "energy_type", "code"], as_index=False).agg(
        total_sales=("sales", "sum"),
        latest_month=("month", "max"),
        latest_sales=("sales", "last"),
    )
    keyword = key(q)
    if keyword:
        g = g.loc[
            g.vehicle.map(key).str.contains(keyword, regex=False)
            | g.vehicle.isin(matching_aliases(keyword))
            | g.maker.map(key).str.contains(keyword, regex=False)
        ]
    if not isinstance(g, pd.DataFrame):
        raise ValueError("车型汇总缺少总销量或最近观测列")
    g = g.sort_values("total_sales", ascending=False).head(limit)
    return {
        "items": [
            {
                "vehicle": vehicle,
                "ambiguous": vehicle in ambiguous,
                "vehicle_id": code or None,
                "maker": maker,
                "energy_type": energy_type,
                "total_sales": int(total_sales),
                "latest_month": latest_month.strftime("%Y-%m"),
                "latest_sales": int(latest_sales),
            }
            for vehicle, maker, energy_type, code, total_sales, latest_month, latest_sales in g.itertuples(
                index=False, name=None
            )
        ]
    }


def get_energy_distribution() -> dict:
    d = energy_totals(view())
    return {
        "labels": d.energy_type.tolist(),
        "sales": [int(x) for x in d.sales],
        "vehicles": [int(x) for x in d.vehicles],
    }
