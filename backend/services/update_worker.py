"""管理已核对的离线快照和后续 Playwright 任务。教师版不写入任何增量。"""

import logging
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from threading import Event

from fastapi import HTTPException

from ..collection.oweidata import CST, TARGETS, collect, now
from ..core import config
from ..core.database import db_conn, is_database_busy
from ..db.migrator import run_migrations
from ..repositories import snapshot_repository as snapshots
from ..repositories.task_repository import (
    advance_started_schedule,
    create_task_run,
    finish_task_run,
    get_scheduler_config,
    interrupt_unfinished_runs,
    require_task_run,
    save_context,
    schedule_due,
    update_task_progress,
)
from ..repositories.user_repository import record_audit_log
from ..schemas.tasks import task_parameters
from ..verification.audit import (
    BUNDLE,
    load_json,
)
from . import desktop_updates, offline_sales
from . import market_service as market
from . import spec_service as sc
from .auth_service import check_write_access
from .sales_publication import add_snapshot, ingest_months, next_month, reload_view, verdict

LOCK = threading.Lock()


def init_update_db():
    """升级表结构，分别在独立事务中装载销量和在售配置。"""
    with db_conn() as c:
        run_migrations(c)
        # 同进程快速重启应用时，之前已接手的采集或研究线程可能仍在收尾。
        # 与任务登记共用写事务边界，只有执行锁空闲时才恢复遗留任务。
        c.execute("BEGIN IMMEDIATE")
        if not LOCK.locked():
            interrupt_unfinished_runs(c, now())
        cfg = get_scheduler_config(c)
        if not cfg["imported"]:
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
        if config.is_desktop() and not cfg["schedule_version"]:
            desktop_updates.restore(c)
    with db_conn() as c:
        sc.initialize(c)
    reload_view()
    offline_sales.recover_web_uploads()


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

    def result(status, detail):
        if kind == "next" and config.is_desktop():
            desktop_updates.record_check(month or None, status)
        return status, detail[:400]

    try:
        with db_conn() as c:
            task = require_task_run(c, idx)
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
        cutoff = task.context.get("sales_cutoff", datetime.now(CST).strftime("%Y-%m"))
        if months[0] >= cutoff:
            return result("已是最新", restored + "已覆盖所有结束的月份，本月尚未结束。")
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
                            return result(
                                "部分失败", restored + f"已自动入库 {new_count} 条。" + note
                            )
                        return result("异常隔离", restored + note)
            if kind != "verify" and s.get("complete"):
                if config.is_desktop():
                    desktop_updates.cache_published(s)
                _refresh_committed_sales()
            if not s["complete"]:
                if s.get("unpublished"):
                    state = "暂无数据"
                    message = (
                        f"已自动入库 {new_count} 条。" if new_count else ""
                    ) + f"{month} 该月暂无数据，保留上次有效记录，稍后可再检查。"
                    return result(state, restored + message)
                raise ValueError(f"查询失败，未确认是否有新数据。{s['error']}")
            if kind == "next":
                rows = s["rows"]
                if not isinstance(rows, list):
                    raise ValueError("销量记录格式异常")
                new_count += len(rows)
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
    return result(state, restored + message)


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
                if config.is_desktop() and state != "中断":
                    task = require_task_run(c, idx)
                    if task.trigger_source == "scheduled" and "scheduled_for" in task.context:
                        # 仅当检查结束才记下次到期时间。中途退出后下次启动仍可补查。
                        # 持写锁重读，避免覆盖运行期间用户刚保存的停用或改期操作。
                        try:
                            desktop_updates.save_plan(get_scheduler_config(c))
                        except (OSError, ValueError):
                            logging.exception("未能保存桌面下次检查时间")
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
            with db_conn() as c:
                context = require_task_run(c, idx).context
            if kind == "offline" or context.get("update_mode") == "auto":
                progress("检查本机离线销量包")
                offline = offline_sales.publish_pending(
                    idx, actor, cutoff=context.get("sales_cutoff")
                )
                if kind == "offline" or offline[0] != "无变化":
                    outcomes.append(offline)
        if kind in ("both", "next", "verify"):
            outcomes.append(sales_job(idx, "next" if kind == "both" else kind, actor))
        if kind in ("full", "transfer"):
            from .history_service import run_full, transfer

            with db_conn() as c:
                context = require_task_run(c, idx).context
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
        try:
            parent = require_task_run(c, parent_task_id)
        except LookupError as exc:
            raise HTTPException(409, "原任务记录不存在，请刷新任务详情") from exc
        if not (parent.can_retry or parent.can_resume) or parent.params != task_parameters(
            kind, sid, limit
        ):
            raise HTTPException(409, "原任务状态或参数已变化，请刷新任务详情")
        targets, completed, context = parent.targets, parent.completed, parent.context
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


def record_dispatch(conn, user, idx, kind, sid=None, limit=8, parent_task_id=None):
    """和本次登记共用写事务。研究重试由同步执行路径在归档成功时调用。"""
    retry = parent_task_id is not None
    detail = (
        f"基于历史任务 #{parent_task_id} ({kind}) 触发重试/续跑 -> 新任务 #{idx}"
        if retry
        else f"触发数据更新任务 kind={kind}, sid={sid}, limit={limit}"
    )
    record_audit_log(
        actor_id=user["id"],
        actor_username=user["username"],
        action=f"update_center.{'retry' if retry else 'run'}.{kind}",
        target_type="ev_run",
        target_id=str(idx),
        result="completed" if kind in ("research", "research_fetch") else "running",
        detail=detail,
        conn=conn,
    )


def start(
    kind,
    actor,
    sid=None,
    limit=8,
    *,
    user=None,
    parent_task_id=None,
    schedule=None,
    cancel: Event | None = None,
):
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
            if cancel is not None and cancel.is_set():
                return None
            operator = check_write_access(c, user) if user is not None else None
            if operator is not None:
                actor = operator["username"]
            idx = _register(c, kind, actor, sid, limit, parent_task_id, schedule)
            if kind in ("sweep", "full"):
                # 旧任务的停止请求可能在提交审计之后才发出。每个任务持有独立信号。
                sc.STOP_SWEEP = Event()
            try:
                threading.Thread(target=worker, daemon=True).start()
                if schedule is not None and not schedule.get("inbox_changed"):
                    advance_started_schedule(c, schedule, time.time())
                if cancel is not None and cancel.is_set():
                    # 新线程仍在等待 ready。撤销任务和周期推进，待下一次启动重新检查。
                    c.rollback()
                    return None
            except BaseException as exc:
                failure = exc
                message = f"任务线程启动失败：{exc}"[:400]
                finish_task_run(c, idx, "失败", message, now(), error_detail=message)
                record_audit_log(
                    actor_id=operator["id"] if operator is not None else None,
                    actor_username=actor,
                    action=f"update_center.start.{kind}",
                    target_type="ev_run",
                    target_id=str(idx),
                    result="failed",
                    detail=message,
                    conn=c,
                )
            else:
                if operator is not None:
                    # 写入失败直接回滚。尚未收到 ready 的线程不会执行任务。
                    record_dispatch(c, operator, idx, kind, sid, limit, parent_task_id)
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
