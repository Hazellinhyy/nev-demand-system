"""管理已核对的离线快照和后续 Playwright 任务。教师版不写入任何增量。"""

import json
import logging
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from threading import Event

import pandas as pd
from fastapi import HTTPException

from ..collection.oweidata import CST, TARGETS, collect, digest, now
from ..core.database import db_conn, is_database_busy
from ..db.migrator import run_migrations
from ..domain.history_clean import baseline, check_unique, clean_month
from ..domain.may_reconcile import boundary_duplicates, same_allocation
from ..domain.sales_quality import import_stage
from ..repositories import snapshot_repository as snapshots
from ..repositories.task_repository import (
    advance_started_schedule,
    create_task_run,
    finish_task_run,
    get_scheduler_config,
    get_task_run_by_id,
    interrupt_unfinished_runs,
    save_context,
    schedule_due,
    update_task_progress,
)
from ..repositories.user_repository import record_audit_log
from ..schemas.tasks import task_parameters
from ..verification.audit import (
    BUNDLE,
    acceptance,
    check_source,
    load_json,
    match_models,
    verify_snapshot,
)
from . import market_service as market
from . import spec_service as sc

LOCK = threading.Lock()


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
        sum(d[-1] in ("原排名相同", "同销量调序") for d in match_models(may["rows"])) if may else 0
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
        result.update(exact_pass=False, passed=False, reason="基线文件已更换，需重新校准")
    return result


def advance(month):
    return (pd.Timestamp(month + "-01") + pd.offsets.MonthBegin()).strftime("%Y-%m")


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
    for month, snap in snapshots.list_published_snapshots(c):
        check_source(snap, month)
        raw.extend(snap["rows"])
        additions.extend(clean_month(snap["rows"]))
        hashes.append((month, snap["sha256"]))
    stages = [market.BASE_IMPORT]
    if hashes:
        stages.append(
            import_stage(
                "新增采集数据 · 原始记录",
                f"销量快照 {hashes[0][0]} 至 {hashes[-1][0]}",
                pd.DataFrame(raw, columns=market.SALES_COLUMNS),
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
                frame = pd.DataFrame(additions, columns=market.SALES_COLUMNS)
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


def _refresh_committed_sales():
    """提交成功后刷新失败时保留已入库的事实，不能声称本次销量未写入。"""
    try:
        reload_view()
    except Exception as exc:
        logging.exception("销量已提交，刷新市场版本失败")
        raise RuntimeError("销量已入库，市场版本刷新失败。请重试本任务或重启服务。") from exc


def sales_job(idx, kind, actor):
    state = "失败"
    message = "任务未完成"
    restored = ""
    new_count = 0
    month = ""
    try:
        with db_conn() as c:
            task = get_task_run_by_id(c, idx)
            months = list(TARGETS) if kind == "verify" else [next_month(c)]
            # 下一月取自 SQLite。上次提交后若前台刷新中断，即使本次已到截止月
            # 或来源仍是空榜，也必须先将已入库的月份重新发布到市场视图。
            stale = (
                kind == "next"
                and market.is_using_teacher()
                and snapshots.published_months(c)
                != dict(market.EXTENDED.published_snapshots).keys()
            )
        if stale:
            _refresh_committed_sales()
            restored = "已从入库快照恢复最新发布版本。"
        cutoff = task["context"].get("sales_cutoff", datetime.now(CST).strftime("%Y-%m"))
        if months[0] >= cutoff:
            return "已是最新", restored + "已覆盖所有结束的月份，本月尚未结束。"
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
                        c, s, actor, verification=(kind == "verify"), task_id=idx
                    )
                except (ValueError, TypeError, KeyError, IndexError) as e:
                    s = {
                        **s,
                        "complete": False,
                        "unpublished": False,
                        "error": str(e)[:220],
                    }
                    ids[month] = add_snapshot(c, s, actor, task_id=idx)
                if kind != "verify" and s.get("complete"):
                    ingest_months(c, snapshot_id=ids[month])
                    current = snapshots.snapshot_record(c, ids[month])
                    if not current or current["state"] != "已入库":
                        reason = current["note"] if current else "缺少当前快照"
                        note = f"{month} 未入库，{reason}"
                        if new_count:
                            return "部分失败", restored + f"已自动入库 {new_count} 条。" + note
                        return "异常隔离", restored + note
            if kind != "verify" and s.get("complete"):
                _refresh_committed_sales()
            if not s["complete"]:
                if s.get("unpublished"):
                    state = "暂无数据"
                    message = (
                        f"已自动入库 {new_count} 条。" if new_count else ""
                    ) + f"{month} 该月暂无数据，保留上次有效记录，稍后可再检查。"
                    return state, restored + message
                raise ValueError(f"查询失败，未确认是否有新数据。{s['error']}")
            if kind == "next":
                new_count += len(s["rows"])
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
                message = (
                    f"5 月按排名销量一致 {g['sales_equal']}/609 · 七列一致 {g['all_equal']}/609"
                )
            else:
                state = "已入库"
                message = f"已自动校验并入库 {len(months)} 个月共 {new_count} 条新记录。"
    except Exception as e:
        state = "部分失败" if new_count else "失败"
        progress = f"已自动入库 {new_count} 条。" if new_count else ""
        message = progress + (f"{month} " if month else "") + str(e)
    return state, (restored + message)[:400]


def _finish_run(idx, state, message):
    """繁忙超时仅重试幂等的终态写入，不重跑采集和发布。"""
    error = message if "失败" in state or state in ("异常隔离", "中断") else None
    finished = now()
    for attempt in range(2):
        try:
            with db_conn() as c:
                finish_task_run(
                    c, idx, state, message, finished, result_summary=message, error_detail=error
                )
            return
        except sqlite3.OperationalError as exc:
            if attempt or not is_database_busy(exc):
                raise
            logging.warning("任务 %s 终态写入遇到数据库忙，重新打开连接并重试一次", idx)


def execute(idx, kind, actor, sid=None, limit=8):
    state = "失败"
    message = "任务未完成"
    outcomes = []

    def progress(msg):
        full_msg = " ".join([v for _, v in outcomes] + [msg])
        with db_conn() as db:
            update_task_progress(db, idx, full_msg, msg)

    try:
        if kind in ("offline", "both"):
            from .offline_sales import publish_pending

            with db_conn() as c:
                context = get_task_run_by_id(c, idx)["context"]
            if kind == "offline" or context.get("update_mode") == "auto":
                progress("检查本机离线销量包")
                offline = publish_pending(idx, actor, cutoff=context.get("sales_cutoff"))
                if kind == "offline" or offline[0] != "无变化":
                    outcomes.append(offline)
        if kind in ("both", "next", "verify"):
            outcomes.append(sales_job(idx, "next" if kind == "both" else kind, actor))
        if kind in ("full", "transfer"):
            from .history_service import run_full, transfer

            with db_conn() as c:
                context = get_task_run_by_id(c, idx)["context"]
            if kind == "full" and "release" not in context:
                outcomes.append(run_full(actor, progress, task_id=idx, context=context))
            if "release" in context:
                outcomes.append(transfer(actor, progress, task_id=idx, release=context["release"]))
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
                        task_id=idx,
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
            else ("部分失败" if any("失败" in k or k == "异常隔离" for k in states) else "已完成")
        )
    except Exception as exc:
        message = str(exc)[:400]
    except BaseException as exc:
        state = "中断"
        message = f"任务执行中断：{type(exc).__name__}"
        raise
    finally:
        try:
            _finish_run(idx, state, message)
        finally:
            LOCK.release()


def _register(c, kind, actor, sid, limit, parent_task_id, schedule):
    targets, completed, context = None, [], {}
    if parent_task_id is not None:
        parent = get_task_run_by_id(c, parent_task_id)
        if (
            not parent
            or not (parent["can_retry"] or parent["can_resume"])
            or parent["params"] != task_parameters(kind, sid, limit)
        ):
            raise HTTPException(409, "原任务状态或参数已变化，请刷新任务详情")
        targets, completed, context = parent["targets"], parent["completed"], parent["context"]
    else:
        if kind in ("specs", "both", "sweep"):
            sweep = kind == "sweep"
            targets = sc.plan(
                c,
                None if sweep else limit,
                sid,
                datetime.now(CST) - timedelta(days=1) if sweep else None,
            )
        if kind in ("next", "both", "offline"):
            context["sales_cutoff"] = datetime.now(CST).strftime("%Y-%m")
        if kind == "transfer":
            from .history_service import current

            context["release"] = current().name
        if schedule is not None:
            context["schedule_version"] = schedule["schedule_version"]
            context["update_mode"] = schedule.get("update_mode", "auto")
            if schedule.get("inbox_changed"):
                context["inbox_changed"] = True
            else:
                context["scheduled_for"] = schedule["next_run"]

    idx = create_task_run(
        c,
        kind,
        actor,
        now(),
        message="正在检查离线销量包" if kind == "offline" else "启动浏览器",
        sid=sid,
        limit=limit,
        parent_task_id=parent_task_id,
        scheduled=schedule is not None,
        targets=targets,
        completed=completed,
        context=context,
    )
    if kind == "full" and parent_task_id is None:
        save_context(c, idx, {"workspace": idx})
    return idx


def start(kind, actor, sid=None, limit=8, *, parent_task_id=None, schedule=None):
    """取得执行锁，复核并登记任务，在线程启动且事务提交后移交执行权。"""
    try:
        task_parameters(kind, sid, limit)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    ready = Event()
    if not LOCK.acquire(False):
        raise HTTPException(409, "请等待当前任务完成")
    accepted = False

    def worker():
        # 主线程仍持有短写事务时不访问外站，也不读取未提交的任务。
        ready.wait()
        if accepted:
            execute(idx, kind, actor, sid, limit)

    try:
        failure = None
        with db_conn() as c:
            c.execute("BEGIN IMMEDIATE")
            if schedule is not None and not schedule_due(c, schedule, time.time()):
                return None
            idx = _register(c, kind, actor, sid, limit, parent_task_id, schedule)
            if kind in ("sweep", "full"):
                sc.STOP_SWEEP.clear()
            try:
                threading.Thread(target=worker, daemon=True).start()
                if schedule is not None and not schedule.get("inbox_changed"):
                    advance_started_schedule(c, schedule, time.time())
            except BaseException as exc:
                failure = exc
                message = f"任务线程启动失败：{exc}"[:400]
                finish_task_run(c, idx, "失败", message, now(), error_detail=message)
                record_audit_log(
                    actor_id=None,
                    actor_username=actor,
                    action=f"update_center.start.{kind}",
                    target_type="ev_run",
                    target_id=str(idx),
                    result="failed",
                    detail=message,
                    conn=c,
                )
        if failure is not None:
            raise failure
        accepted = True
        return {"id": idx}
    except HTTPException:
        raise
    except Exception:
        # 登记事务本身若失败，仍保留错误信息，不能靠同一事务写失败记录。
        logging.exception("采集任务登记或启动失败，类型 %s，父任务 %s", kind, parent_task_id)
        raise
    finally:
        ready.set()
        if not accepted:
            LOCK.release()


def published_rows():
    if not market.is_using_teacher():
        raise HTTPException(409, "当前销量数据与核验依据不一致，无法执行此项更新")
    with db_conn() as c:
        added, _, _ = _published_additions(c)
    return list(baseline()) + added
