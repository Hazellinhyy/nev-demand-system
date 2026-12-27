"""在线、随包和离线销量使用相同的校验、月序及快照发布规则。"""

import json
import threading
from datetime import datetime

import pandas as pd
from fastapi import HTTPException

from ..collection.oweidata import CST, TARGETS, digest, now
from ..core.database import db_conn
from ..domain.history_clean import baseline, check_unique, clean_month
from ..domain.may_reconcile import boundary_duplicates, same_allocation
from ..domain.sales_quality import import_stage
from ..repositories import snapshot_repository as snapshots
from ..verification.audit import (
    acceptance,
    check_source,
    match_models,
    verify_snapshot,
)
from . import market_service as market
from . import spec_service as sc


def add_snapshot(c, s, origin, verification=False, *, task_id=None):
    month = s["month"]
    state = "暂无数据" if s.get("unpublished") else "失败"
    if s.get("complete") or s.get("unpublished"):
        result = verify_snapshot(s, month)
        if result["status"] == "failed":
            raise ValueError(result["message"])
        if result["status"] == "verified":
            state = "对照样本" if month == "2026-05" or verification else "待校验"
    return snapshots.save_snapshot(c, s, state, origin, now(), task_id=task_id)


def verdict(c):
    oct_data, may = snapshots.get_verification_pair(c)
    result = acceptance(oct_data, may)
    result["model_equal"] = (
        sum(d[-1] in ("原排名相同", "同销量调序") for d in match_models(may["rows"])) if may else 0
    )
    result["sales_pass"] = False
    result["allocation_pass"] = False
    if not market.is_using_teacher():
        result.update(exact_pass=False, passed=False, reason="基线文件已更换，需重新校准")
        return result
    if oct_data is None or may is None:
        return result
    try:
        for snap, month in zip((oct_data, may), TARGETS):
            check_source(snap, month)
        result["allocation_pass"] = same_allocation(may["rows"])
        result["sales_pass"] = (
            result["allocation_pass"]
            and result["sales_equal"] == 609
            and result["retrieved"] == 609
        )
    except (ValueError, KeyError):
        pass
    return result


def advance(month: str) -> str:
    date = datetime.strptime(month, "%Y-%m")
    year, offset = divmod(date.month, 12)
    return f"{date.year + year:04d}-{offset + 1:02d}"


def next_month(c):
    ready = snapshots.published_months(c)
    month = "2026-06"
    while month in ready:
        month = advance(month)
    return month


def ingest_months(c, *, snapshot_id: int | None = None):
    rows = snapshots.list_pending_snapshots(c)
    if snapshot_id is not None:
        rows = [row for row in rows if row["id"] == snapshot_id]
    if not rows:
        return 0
    valid = verdict(c)["sales_pass"]
    total = 0
    for r in rows:
        month = r["month"]
        state = "异常隔离"
        try:
            snap = json.loads(r["body"])
            check_source(snap, month)
            if not valid:
                raise ValueError("重叠月的销量、车系归属或来源验证未通过")
            repeats = boundary_duplicates(snap)
            if repeats and r["origin"] != "随包实测":
                raise ValueError(f"跨页重复且销量相同，等待后续重采 {repeats[:5]}")
            if r["origin"] != "随包实测":
                check_unique(snap["rows"])
            clean_month(snap["rows"])
            if month >= datetime.now(CST).strftime("%Y-%m"):
                raise ValueError("该月尚未结束")
            if month != next_month(c):
                raise ValueError("已有相同月份或前一月缺失")
            if any(
                not str(row[2] or "").strip() or not str(row[4] or "").strip()
                for row in snap["rows"]
            ):
                raise ValueError("车系或厂商缺失")
            state = "已入库"
            total += len(snap["rows"])
            note = (
                f"同销量组已按原件摘要和分榜证据修复，原排名 {repeats}"
                if repeats
                else "整月、排名、字段和分页摘要校验通过"
            )
        except (ValueError, TypeError, KeyError, IndexError) as e:
            note = str(e)[:180]
        snapshots.review_snapshot(c, r["id"], state, now(), note)
    return total


def _published_additions(c):
    additions = []
    hashes = []
    raw = []
    expected = "2026-06"
    for month, snap in snapshots.list_published_snapshots(c):
        if month != expected:
            raise ValueError(f"已发布快照月份不连续，预期 {expected}，实际 {month}")
        check_source(snap, month)
        rows = snap["rows"]
        if not isinstance(rows, list):
            raise ValueError(f"{month} 销量记录格式异常")
        raw.extend(rows)
        additions.extend(clean_month(rows))
        hashes.append((month, snap["sha256"]))
        expected = advance(month)
    stages = [market.BASE_IMPORT]
    if hashes:
        stages.append(
            import_stage(
                "新增采集数据 · 原始记录",
                f"销量快照 {hashes[0][0]} 至 {hashes[-1][0]}",
                pd.DataFrame(raw, columns=pd.Index(market.SALES_COLUMNS)),
                len(additions),
            )
        )
    return additions, tuple(hashes), tuple(stages)


_RELOAD_LOCK = threading.Lock()


def reload_view():
    # 只串行化发布者。读取中的请求保留原视图，无需等待重新标注完成。
    with _RELOAD_LOCK:
        extended = market.get_raw_sales()
        if not market.is_using_teacher():
            market.publish_extended(extended, 0, None)
            return
        with db_conn() as c:
            c.execute("BEGIN")
            additions, hashes, stages = _published_additions(c)
            updated_at = snapshots.last_sales_update(c)
            spec_records = sc.active(c)
        revision = digest([r["fingerprint"] for r in spec_records]) if spec_records else None
        reasons = []
        if additions or spec_records:
            source = extended[market.SALES_COLUMNS]
            if additions:
                frame = pd.DataFrame(additions, columns=pd.Index(market.SALES_COLUMNS))
                frame["month"] = pd.to_datetime(frame.month, format="%Y-%m")
                source = pd.concat([source, frame], ignore_index=True)
            extended = market.annotate(source, market.get_specs_df(), spec_records, reasons=reasons)
        market.publish_extended(
            extended,
            len(spec_records),
            revision,
            hashes,
            reasons=tuple(reasons),
            imports=stages,
            updated_at=updated_at,
        )


def published_rows(snapshot: market.MarketSnapshot):
    if not market.is_using_teacher():
        raise HTTPException(409, "当前销量数据与核验依据不一致，无法执行此项更新")
    try:
        with db_conn() as c:
            added, hashes, _ = _published_additions(c)
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        raise HTTPException(409, "已入库销量快照未通过核验，无法导出历史数据") from exc
    if hashes != snapshot.published_snapshots:
        raise HTTPException(409, "数据版本正在切换，请稍后重新导出。若持续失败，请重试更新任务。")
    return list(baseline()) + added
