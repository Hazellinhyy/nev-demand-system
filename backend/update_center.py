"""管理已核对的离线快照和后续 Playwright 任务。教师版不写入任何增量。"""

import json
import re
import threading
from datetime import datetime

import pandas as pd
from fastapi import HTTPException

from . import spec_center as sc
from .audit import BUNDLE, acceptance, check_source, load_json, match_models
from .core.database import db_conn
from .db.migrator import run_migrations
from .history_clean import baseline, check_unique, clean_month
from .may_reconcile import boundary_duplicates, same_allocation
from .oweidata import CST, TARGETS, collect, digest, now
from .repositories import snapshot_repository as snapshots
from .repositories.task_repository import (
    create_task_run,
    finish_task_run,
    get_scheduler_config,
    interrupt_unfinished_runs,
    update_task_progress,
)
from .services import market_service as market

LOCK = threading.Lock()


def add_snapshot(c, s, origin, verification=False):
    month = s["month"]
    state = "暂无数据" if s.get("unpublished") else "失败"
    if s.get("complete"):
        check_source(s, month)
        state = "对照样本" if month == "2026-05" or verification else "待校验"
    return snapshots.save_snapshot(c, s, state, origin, now())


def init_update_db():
    """升级表结构，分别在独立事务中装载销量和在售配置。"""
    with db_conn() as c:
        run_migrations(c)
        interrupt_unfinished_runs(c, now())
        if not get_scheduler_config(c)["imported"]:
            ids = {}
            for path in sorted(BUNDLE.glob("20??-??.json")):
                s = load_json(path)
                if s["month"] != path.stem:
                    raise RuntimeError("快照月份和文件名不一致")
                ids[path.stem] = add_snapshot(c, s, "随包实测")
            snapshots.set_verification_pair(
                c, ids.get("2026-10"), ids.get("2026-05"), imported=True
            )
        snapshots.normalize_legacy_states(c)
        ingest_months(c)
    with db_conn() as c:
        sc.initialize(c)
    reload_view()


def verdict(c):
    oct_data, may = snapshots.get_verification_pair(c)
    result = acceptance(oct_data, may)
    result["model_equal"] = (
        sum(d[-1] in ("原排名相同", "同销量调序") for d in match_models(may["rows"]))
        if may
        else 0
    )
    result["sales_pass"] = False
    result["allocation_pass"] = False
    try:
        for snap, month in zip((oct_data, may), TARGETS):
            check_source(snap, month)
        result["allocation_pass"] = market.is_using_teacher() and same_allocation(may["rows"])
        result["sales_pass"] = (
            result["allocation_pass"]
            and result["sales_equal"] == 609
            and result["retrieved"] == 609
        )
    except (ValueError, KeyError):
        pass
    if not market.is_using_teacher():
        result.update(
            exact_pass=False, passed=False, reason="基线文件已更换，需重新校准"
        )
    return result


def advance(month):
    return (pd.Timestamp(month + "-01") + pd.offsets.MonthBegin()).strftime("%Y-%m")


def next_month(c):
    ready = snapshots.published_months(c)
    month = "2026-06"
    while month in ready:
        month = advance(month)
    return month


def ingest_months(c):
    rows = snapshots.list_pending_snapshots(c)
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
    for month, snap in snapshots.list_published_snapshots(c):
        check_source(snap, month)
        additions.extend(clean_month(snap["rows"]))
    return additions


def reload_view():
    with db_conn() as c:
        additions = _published_additions(c)
        spec_records = sc.active(c)
    revision = digest([r["fingerprint"] for r in spec_records])[:10]
    extended = market.get_raw_sales()
    if (additions or spec_records) and market.is_using_teacher():
        source = extended[market.SALES_COLUMNS]
        if additions:
            frame = pd.DataFrame(additions, columns=market.SALES_COLUMNS)
            frame["month"] = pd.to_datetime(frame.month, format="%Y-%m")
            source = pd.concat([source, frame], ignore_index=True)
        extended = market.annotate(source, market.get_specs_df(), spec_records)
    # 标注成功才发布新版本，失败时沿用上一份完整视图及其元数据。
    market.EXTENDED = extended
    market.APPROVED_SPEC_COUNT = len(spec_records)
    market.SPEC_REV = revision


def sales_job(idx, kind, actor):
    state = "失败"
    message = "任务未完成"
    try:
        with db_conn() as c:
            months = list(TARGETS) if kind == "verify" else [next_month(c)]
        cutoff = datetime.now(CST).strftime("%Y-%m")
        if months[0] >= cutoff:
            state = "已是最新"
            message = "已覆盖所有结束的月份，本月尚未结束。"
            return state, message
        new_count = 0
        ids = {}
        for month in months:

            def update(s):
                step_text = f"{s['month']} · {s['step']} · {len(s['rows'])} 条"
                with db_conn() as db:
                    update_task_progress(db, idx, step_text, s["step"])

            update({"month": month, "step": "正在查询网页", "rows": []})
            s = collect(month, update)
            if s.get("month") != month:
                raise ValueError("返回月份与请求不符")
            with db_conn() as c:
                c.execute("BEGIN IMMEDIATE")
                try:
                    ids[month] = add_snapshot(
                        c, s, actor, verification=(kind == "verify")
                    )
                except (ValueError, TypeError, KeyError, IndexError) as e:
                    s = {
                        **s,
                        "complete": False,
                        "unpublished": False,
                        "error": str(e)[:220],
                    }
                    ids[month] = add_snapshot(c, s, actor)
                if kind != "verify" and s.get("complete"):
                    n = ingest_months(c)
                    if not n:
                        reason = snapshots.snapshot_note(c, ids[month])
                        return "异常隔离", f"{month} 未入库，{reason}"
            if kind != "verify" and s.get("complete"):
                reload_view()
            if not s["complete"]:
                if s.get("unpublished"):
                    state = "暂无数据"
                    message = (
                        f"已自动入库 {new_count} 条。" if new_count else ""
                    ) + f"{month} 该月暂无数据，保留上次有效记录，稍后可再检查。"
                    return state, message
                raise ValueError(
                    (f"已自动入库 {new_count} 条。" if new_count else "")
                    + f"{month} 查询失败，未确认是否有新数据。{s['error']}"
                )
            new_count += len(s["rows"])
            if kind == "next":
                with db_conn() as c:
                    following = next_month(c)
                if following < cutoff and following > month:
                    months.append(following)
        with db_conn() as c:
            if kind == "verify":
                snapshots.set_verification_pair(c, ids["2026-10"], ids["2026-05"])
                g = verdict(c)
                state = "严格一致" if g["exact_pass"] else "存在差异"
                if not g["allocation_pass"]:
                    c.rollback()
                    return (
                        "异常隔离",
                        "5 月车系和销量组合与复核表不一致，保留上次通过的对照快照。",
                    )
                message = f"5 月按排名销量一致 {g['sales_equal']}/609 · 七列一致 {g['all_equal']}/609"
            else:
                state = "已入库"
                message = (
                    f"已自动校验并入库 {len(months)} 个月共 {new_count} 条新记录。"
                )
    except Exception as e:
        message = str(e)[:400]
    return state, message


def execute(idx, kind, actor, sid=None, limit=8):
    state = "失败"
    message = "任务未完成"
    outcomes = []

    def progress(msg):
        full_msg = " ".join([v for _, v in outcomes] + [msg])
        with db_conn() as db:
            update_task_progress(db, idx, full_msg, msg)

    try:
        if kind in ("both", "next", "verify"):
            outcomes.append(sales_job(idx, "next" if kind == "both" else kind, actor))
        if kind in ("full", "transfer"):
            from .services.history_service import run_full, transfer

            result = (run_full if kind == "full" else transfer)(actor, progress)
            outcomes.append(result)
            if kind == "full" and result[0] in ("已完成", "部分失败"):
                outcomes.append(transfer(actor, progress))
        if kind in ("both", "specs", "catalog", "sweep"):
            try:
                progress("正在连接汽车之家")
                outcomes.append(
                    sc.run(
                        actor,
                        progress,
                        sid,
                        None if kind == "sweep" else limit,
                        kind == "catalog",
                    )
                )
            except Exception as exc:
                outcomes.append(("失败", "汽车之家未完成。" + str(exc)[:280]))
        if kind in ("specs", "both", "full", "transfer", "sweep"):
            reload_view()
        message = " ".join(v for _, v in outcomes)
        states = [k for k, _ in outcomes]
        state = (
            states[0]
            if len(states) == 1 or all(k == "失败" for k in states)
            else (
                "部分失败"
                if any("失败" in k or k == "异常隔离" for k in states)
                else "已完成"
            )
        )
    except Exception as exc:
        message = str(exc)[:400]
    finally:
        try:
            err_detail = (
                message
                if ("失败" in state or state == "异常隔离")
                else None
            )
            with db_conn() as c:
                finish_task_run(
                    c,
                    idx,
                    state,
                    message,
                    now(),
                    result_summary=message,
                    error_detail=err_detail,
                )
        finally:
            LOCK.release()


def start(kind, actor, sid=None, limit=8):
    if sid is not None and (
        kind != "specs" or not re.fullmatch("[1-9][0-9]{0,6}", sid)
    ):
        raise HTTPException(400, "请指定有效车系编号")
    if not 1 <= limit <= 50:
        raise HTTPException(400, "每批限 1 到 50 个车系")
    if kind not in (
        "verify",
        "next",
        "both",
        "specs",
        "catalog",
        "sweep",
        "full",
        "transfer",
    ):
        raise HTTPException(400, "任务类型错误")
    if not LOCK.acquire(False):
        raise HTTPException(409, "请等待当前任务完成")
    try:
        if kind in ("sweep", "full"):
            sc.STOP_SWEEP.clear()
        with db_conn() as c:
            idx = create_task_run(c, kind, actor, now(), "运行中", "启动浏览器")
        threading.Thread(
            target=execute, args=(idx, kind, actor, sid, limit), daemon=True
        ).start()
        return {"id": idx}
    except Exception:
        LOCK.release()
        raise


def published_rows():
    if not market.is_using_teacher():
        raise HTTPException(409, "教师工作簿与交付版本不同")
    with db_conn() as c:
        added = _published_additions(c)
    return list(baseline()) + added
