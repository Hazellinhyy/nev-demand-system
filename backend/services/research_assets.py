"""教师原件和补证包。每个快照独立寻址，不写回正式销量和配置。"""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from fastapi import HTTPException

from ..collection.oweidata import now
from ..core.config import RESEARCH_DIR, ROOT
from ..core.database import db_conn
from ..core.files import cached_sha256
from ..domain.teacher_books import LABELS, MAKERS, inspect_template, month_at
from ..repositories import research_repository as repo
from ..repositories.dataset_files import ArchiveError, verified_bytes
from ..repositories.task_repository import (
    create_task_run,
    finish_task_run,
    update_task_progress,
)
from ..repositories.user_repository import record_audit_log
from .auth_service import check_write_access
from .market_service import MarketSnapshot
from .update_worker import LOCK, record_dispatch


def _read(path: Path, digest: str) -> bytes:
    if not path.is_file() or path.is_symlink():
        raise HTTPException(409, "研究资料缺失，请联系管理员恢复归档")
    blob = path.read_bytes()
    if sha256(blob).hexdigest() != digest:
        raise HTTPException(409, "研究资料校验未通过，请联系管理员")
    return blob


def manifest() -> dict[str, str]:
    file = RESEARCH_DIR / "manifest.json"
    if not file.is_file() or file.is_symlink():
        raise HTTPException(409, "缺少有效研究资料清单")
    sources = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(sources, dict) or any(Path(name).name != name for name in sources):
        raise HTTPException(409, "研究附件路径无效")
    return sources


def builtin_books() -> list[tuple[str, dict]]:
    books = []
    for name, digest in manifest().items():
        if not name.endswith(".xlsx"):
            continue
        book = inspect_template(_read(RESEARCH_DIR / name, digest))
        if not book:
            raise HTTPException(409, "无法识别研究工作簿，请恢复原件")
        books.append((name, book))
    if len(books) != 5 or {b.get("vehicle") for _, b in books} != set(MAKERS) | {None}:
        raise HTTPException(409, "请恢复四车销量和电池月报的完整研究资料")
    return books


def teacher_catalog() -> list[dict]:
    result = []
    try:
        for name, book in builtin_books():
            path = RESEARCH_DIR / name
            result.append(
                dict(
                    asset_key="teacher_" + book["sha256"][:12],
                    name=book["vehicle"] + "月度销量"
                    if book["kind"] == "rolling"
                    else "全国动力电池月报",
                    source_type="专题研究档案",
                    unit="个月",
                    file_type=".xlsx",
                    version=book["sha256"][:12],
                    updated_at=datetime.fromtimestamp(path.stat().st_mtime)
                    .astimezone()
                    .isoformat(),
                    size_bytes=path.stat().st_size,
                    row_count=len(book["rows"]),
                    time_range=book["time_range"],
                    status="研究对照",
                    sha256=book["sha256"],
                    usage_scope="仅供研究使用，销量实绩与预测值分开统计",
                )
            )
    except (HTTPException, OSError, ValueError):
        # 研究附件异常不阻塞普通数据归档，研究页会报告原始错误。
        return []
    return result


def books_for(user: dict, *, include_id: bool = False) -> list[dict]:
    books = [dict(b, name=name, key=b["sha256"], builtin=True) for name, b in builtin_books()]
    rows = repo.approved_books(tuple(LABELS.values()))
    for r in rows:
        if any(b["sha256"] == r["sha256"] for b in books):
            continue
        try:
            book = inspect_template(verified_bytes(r))
        except ArchiveError:
            continue
        if book:
            books.append(dict(book, name=r["original_name"], key=r["sha256"], builtin=False))
            if include_id:
                books[-1]["archive_id"] = r["id"]
    return books


def _seed() -> tuple[str, dict]:
    expected = manifest().get("supplements.json")
    if not expected:
        raise HTTPException(409, "未找到核验清单，请恢复研究资料包")
    raw = _read(RESEARCH_DIR / "supplements.json", expected)
    obj = json.loads(raw)
    return expected, obj


def get_release(release_id: int | None = None) -> tuple[str, dict]:
    if release_id is not None:
        row = repo.read_release(release_id)
        if not row:
            raise HTTPException(404, "找不到该批次")
        if sha256(row["payload"].encode()).hexdigest() != row["digest"]:
            raise HTTPException(409, "补证归档损坏")
        return row["digest"], json.loads(row["payload"])
    return _seed()


def sync_release(user: dict, *, parent_task_id: int | None = None) -> dict:
    """只接收项目核验包。和整月销量任务共用排他锁及运行记录。"""

    if not LOCK.acquire(blocking=False):
        raise HTTPException(409, "有采集任务正在运行")
    try:
        with db_conn() as c:
            c.execute("BEGIN IMMEDIATE")
            check_write_access(c, user)
            run = create_task_run(
                c,
                "research",
                user["username"],
                now(),
                message="核验研究资料与行业月报",
                parent_task_id=parent_task_id,
            )
        try:
            books = builtin_books()
            _, obj = _seed()
            validate_entries(obj)
            if not books:
                raise ValueError("缺少研究资料")
            with db_conn() as c:
                update_task_progress(c, run, "核验统计口径与来源", "建立独立月报快照")
            with db_conn() as c:
                payload = json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False)
                digest = sha256(payload.encode()).hexdigest()
                c.execute("BEGIN IMMEDIATE")
                check_write_access(c, user)
                rid, inserted = repo.archive(c, digest, now(), user["username"], run, payload)
                msg = f"补充资料批次 #{rid}，{len(obj['items'])} 条，" + (
                    "新归档" if inserted else "复用已有版本"
                )
                finish_task_run(c, run, "完成", msg, now())
                record_audit_log(
                    actor_id=user["id"],
                    actor_username=user["username"],
                    action="research.sync",
                    target_type="research_release",
                    target_id=str(rid),
                    result="success",
                    detail=msg,
                    conn=c,
                )
                if parent_task_id is not None:
                    record_dispatch(c, user, run, "research", parent_task_id=parent_task_id)
            return dict(id=run, release_id=rid, message=msg, inserted=bool(inserted))
        except Exception as ex:
            with db_conn() as c:
                finish_task_run(
                    c,
                    run,
                    "失败",
                    "补充资料校验未通过，已保留上一版。",
                    now(),
                    error_detail=str(ex)[:300],
                )
            if isinstance(ex, HTTPException) and ex.status_code in (401, 403):
                raise
            raise HTTPException(409, "补充资料校验未通过，已保留上一版。") from ex
    finally:
        LOCK.release()


def validate_entries(obj: dict) -> None:
    keys = set()
    required = {
        "sales": ["sales", "year_total"],
        "industry": ["auto", "nev", "production"],
        "wholesale": ["auto", "nev", "production"],
        "structure": ["bev", "phev", "erev", "passenger"],
        "battery": ["total", "lfp", "ncm"],
    }
    for item in obj["items"]:
        kind, m, val = item["domain"], item["month"], item["values"]
        key = kind, m, item.get("vehicle")
        if key in keys or not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", m):
            raise ValueError(f"月份重复或无效 {key}")
        keys.add(key)
        if not item["urls"] or not all(u.startswith("https://") for u in item["urls"]):
            raise ValueError(f"{key} 缺可核验网址")
        if any(
            type(val[k]) not in (float, int) or not 0 <= val[k] < 10000000 for k in required[kind]
        ):
            raise ValueError(f"{key} 数值异常")
        if (
            kind == "structure"
            and abs(sum(val[k] for k in required[kind][:3]) - val["passenger"]) > 0.21
        ):
            raise ValueError(f"{m} 乘用车分项冲突")
        if kind == "battery" and val["lfp"] + val["ncm"] > val["total"] + 0.11:
            raise ValueError(f"{m} 装车量分项冲突")
        if kind in ("industry", "wholesale") and val["nev"] > val["auto"]:
            raise ValueError(f"{m} 新能源销量超过总量")
    if not keys:
        raise ValueError("补证内容为空")


def reconcile(book: dict, items: list[dict], snapshot: MarketSnapshot) -> list[dict]:
    source = snapshot.sales
    sub = source.loc[source.vehicle.eq(book["vehicle"]) & source.maker.eq(book["maker"])]
    keyed = defaultdict(list)
    for month, sales in zip(sub.month, sub.sales, strict=True):
        keyed[month.strftime("%Y-%m")].append(int(sales))
    ext = {
        e["month"]: e for e in items if e["domain"] == "sales" and e["vehicle"] == book["vehicle"]
    }
    checks = []
    for r in book["rows"]:
        m = r["month"]
        actual = r["actual"]
        matched = keyed[m]
        other = ext.get(m, {})
        independent = other.get("values", {}).get("sales")
        current = matched[0] if len(matched) == 1 else None
        observed = current
        if len(matched) > 1:
            status = "同月多条待核实"
        elif actual is not None:
            status = (
                "当前版未覆盖" if current is None else ("一致" if current == actual else "销量冲突")
            )
        elif current is not None:
            status = "项目实绩" if independent in (None, current) else "外部值冲突"
            if independent not in (None, current):
                observed = None
        elif independent is not None:
            status = "外部核验"
            observed = independent
        else:
            status = "待发布"
        year_total = other.get("values", {}).get("year_total")
        reconstructed = None
        if year_total is not None and observed is not None:
            prior = [keyed[f"{m[:4]}-{j:02}"] for j in range(1, int(m[-2:]))]
            if all(len(entries) == 1 for entries in prior):
                reconstructed = sum(row[0] for row in prior) + observed
                if reconstructed != year_total and current is None:
                    status = "外部累计冲突"
                    observed = None
        checks.append(
            dict(
                month=m,
                row=r["row"],
                teacher=actual,
                project=current,
                external=independent,
                year_total=year_total,
                reconstructed=reconstructed,
                published=other.get("published"),
                source=other.get("urls", [None])[0],
                status=status,
                observed=observed,
            )
        )
    return checks


def event_signals(book: dict) -> list[dict]:
    events = []
    for r in book["features"]:
        if r["kind"] in (
            "price_level_median_wan",
            "attention_score",
            "review_signal",
            "launch_refit_event",
            "policy",
        ):
            if (
                not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", str(r["month"]))
                or type(r["value"]) not in (int, float)
                or not 0 <= r["value"] <= 1000
                or not re.match(r"^https?://", str(r["url"]))
                or r["month"] > book["cutoff"]
            ):
                continue
            events.append(
                dict(
                    kind=r["kind"],
                    month=r["month"],
                    available=r["month"],
                    value=r["value"],
                    url=r["url"],
                    row=r["row"],
                )
            )
    # 原表的 9 月回顾证据与 6 月事件分列。仅已核验的原件使用更早公告。
    if book["vehicle"] == "零跑C11" and book["builtin"]:
        events = [
            e for e in events if not (e["kind"] == "launch_refit_event" and e["month"] == "2026-09")
        ]
        events.append(
            dict(
                kind="launch_refit_event",
                month="2026-06",
                available="2026-06",
                value=1,
                url="https://auto.sina.com.cn/newcar/2026-06-16/detail-inicnyqn6659222.shtml",
                published="2026-06-16",
                row=None,
            )
        )
    return events


def battery_months(book: dict, items: list[dict]) -> list[dict]:
    result: dict[str, dict] = {}
    for row in book["rows"]:
        m = row["month"]
        record: dict = {"month": m, "sources": {}, "issues": []}
        for domain, entry in row.items():
            if domain == "month":
                continue
            vals = dict(entry["values"])
            if domain == "structure" and "CAAM" in str(entry["scope"]):
                # 原表全行业插混可能含增程，禁止混入乘用车分项。
                domain = "industry_structure"
            record[domain] = vals
            record["sources"][domain] = [{k: v for k, v in entry.items() if k != "values"}]
        result[m] = record
    for item in items:
        m, domain = item["month"], item["domain"]
        if domain == "sales" or m < book["rows"][0]["month"]:
            continue
        record = result.setdefault(m, dict(month=m, sources={}, issues=[]))
        values = record.setdefault(domain, {})
        for k, v in item["values"].items():
            if values.get(k) is not None and values[k] != v:
                record["issues"].append(f"{domain}.{k} 原值 {values[k]} 与补证 {v} 冲突")
            else:
                values[k] = v
        record["sources"].setdefault(domain, []).append(item)
    for record in result.values():
        for key in ("battery", "capacity", "industry", "wholesale", "structure"):
            record.setdefault(key, {})
        b = record["battery"]
        dates = [s["published"] for s in record["sources"].get("battery", []) if s.get("published")]
        assumed = (
            date.fromisoformat(month_at(record["month"], 2) + "-01") - timedelta(days=1)
        ).isoformat()
        record["assumed_date"] = not bool(dates)
        record["available"] = min(dates) if dates else assumed
        # 全国装车量、乘用车动力结构与容量不是同一份月报，不能共用装车量发布日期。
        # 只有完整同口径来源才能证明该组数据已发布。无日期时与装车量一样按次月末假设。
        available = {}
        for domain, keys in (
            ("structure", ("bev", "phev", "erev")),
            ("capacity", ("bev_kwh", "phev_kwh", "erev_kwh")),
        ):
            if not all(record[domain].get(k) is not None for k in keys):
                continue
            published = [
                source["published"]
                for source in record["sources"].get(domain, [])
                if source.get("published")
                and all(source.get("values", {}).get(k) == record[domain][k] for k in keys)
            ]
            available[domain] = min(published) if published else assumed
        record["scenario_available"] = max(available.values()) if len(available) == 2 else None
        record["verified"] = any(src.get("urls") for src in record["sources"].get("battery", []))
        if all(b.get(k) is not None for k in ("total", "lfp", "ncm")):
            b["residual"] = round(b["total"] - b["lfp"] - b["ncm"], 4)
        for d in ("industry", "wholesale"):
            a = record[d]
            if a.get("auto") and a.get("nev") is not None:
                a["calculated_share"] = round(100 * a["nev"] / a["auto"], 2)
                if a.get("share") is not None and abs(a["calculated_share"] - a["share"]) > 0.2:
                    record["issues"].append(f"{d} 渗透率与复算值不同")
    return [result[m] for m in sorted(result)]


@lru_cache(maxsize=2)
def _configurations(path: Path, digest: str) -> dict[str, list[dict]]:
    index = defaultdict(list)
    with path.open(encoding="gb18030", newline="") as f:
        reader = csv.reader(f)
        head = next(reader)
        col = head.index("电池能量(kWh)")
        for i, r in enumerate(reader, 2):
            car = r[0].split(" ")[0]
            if car not in MAKERS or r[3] != MAKERS[car] or not re.fullmatch(r"20\d\d\.\d\d", r[6]):
                continue
            if not re.fullmatch(r"\d+(?:\.\d+)?", r[col]) or not float(r[col]) > 0:
                continue
            index[car].append(
                dict(
                    name=r[0],
                    energy=r[5],
                    start=r[6].replace(".", "-"),
                    kwh=float(r[col]),
                    row=i,
                )
            )
    return index


def vehicle_ranges(cutoff: str, snapshot: MarketSnapshot) -> list[dict]:
    path = ROOT / "结果数据" / "汽车之家_全部已入库配置.csv"
    if not path.is_file():
        return []
    expected = json.loads((path.parent / "校验摘要.json").read_text(encoding="utf-8"))[path.name][
        "sha256"
    ]
    if cached_sha256(path) != expected:
        raise HTTPException(409, "车型配置数据校验未通过")
    configs = _configurations(path, expected)
    frame = snapshot.sales
    data = frame.loc[frame.month.dt.strftime("%Y-%m") <= cutoff]
    output = []
    for car, maker in MAKERS.items():
        selected = data[data.vehicle.eq(car) & data.maker.eq(maker)]
        if not len(selected):
            continue
        m = selected.month.max()
        match = selected.loc[selected.month.eq(m)]
        sales = int(match.sales.iloc[0]) if len(match) == 1 else None
        when = m.strftime("%Y-%m")
        valid = [r for r in configs[car] if r["start"] <= when]
        caps = [r["kwh"] for r in valid]
        output.append(
            dict(
                vehicle=car,
                month=when,
                sales=sales,
                configs=valid,
                digest=expected,
                low=min(caps) * sales / 1e6 if caps and sales is not None else None,
                high=max(caps) * sales / 1e6 if caps and sales is not None else None,
            )
        )
    return output


def fetch_release(
    user: dict,
    domain: str,
    month: str,
    url: str,
    base_id: int | None = None,
    *,
    parent_task_id: int | None = None,
) -> dict:
    """只创建候选版本。保留旧版本及失败任务参数，便于复核和重试。"""
    from .research_collection import collect_month, validate_source

    # 在写入可重试的来源前做白名单校验，拒绝带身份信息的地址。
    try:
        validate_source(domain, month, url)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc

    if not LOCK.acquire(blocking=False):
        raise HTTPException(409, "有采集任务正在运行")
    try:
        # 批次是只读快照。先确认存在并校验摘要，不为无效的输入创建无法重试的任务。
        _, base = get_release(base_id)
        with db_conn() as c:
            c.execute("BEGIN IMMEDIATE")
            check_write_access(c, user)
            run = create_task_run(
                c,
                "research_fetch",
                user["username"],
                now(),
                message=f"读取 {month} 月报",
                parent_task_id=parent_task_id,
            )
            repo.add_source(c, run, domain, month, url, base_id)
        try:
            additions = collect_month(domain, month, url)
            if not additions or any(r["month"] != month for r in additions):
                raise ValueError("返回内容缺失或月份不匹配")
            by_key = {(r["domain"], r["month"], r.get("vehicle")): r for r in base["items"]}
            for new in additions:
                by_key[new["domain"], month, None] = new
            obj = {"items": list(by_key.values()), "checked": now()[:10]}
            validate_entries(obj)
            payload = json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False)
            digest = sha256(payload.encode()).hexdigest()
            with db_conn() as c:
                c.execute("BEGIN IMMEDIATE")
                check_write_access(c, user)
                rid, _ = repo.archive(c, digest, now(), user["username"], run, payload)
                msg = f"{month} 已建立候选批次 #{rid}，不切换市场数据"
                finish_task_run(c, run, "完成", msg, now())
                record_audit_log(
                    actor_id=user["id"],
                    actor_username=user["username"],
                    action="research.fetch",
                    target_type="research_release",
                    target_id=str(rid),
                    result="success",
                    detail=msg,
                    conn=c,
                )
                if parent_task_id is not None:
                    record_dispatch(c, user, run, "research_fetch", parent_task_id=parent_task_id)
            return dict(id=run, release_id=rid, message=msg, items=additions)
        except Exception as exc:
            with db_conn() as c:
                finish_task_run(
                    c, run, "失败", "补采失败，已保留原批次。", now(), error_detail=str(exc)[:220]
                )
            if isinstance(exc, HTTPException) and exc.status_code in (401, 403):
                raise
            raise HTTPException(
                409, "补采失败，已保留原批次。请核对月报链接、月份和统计口径。"
            ) from exc
    finally:
        LOCK.release()


def retry_collection(user: dict, task_id: int) -> dict:
    r = repo.read_source(task_id)
    if not r:
        raise HTTPException(404, "缺少历史采集参数")
    return fetch_release(
        user, r["domain"], r["month"], r["url"], r["base_id"], parent_task_id=task_id
    )
