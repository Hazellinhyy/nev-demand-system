"""管理已核对的离线快照和后续 Playwright 任务。教师版不写入任何增量。"""

import json
import re
import threading
import time
from datetime import datetime

import pandas as pd
from fastapi import Depends, HTTPException
from fastapi.responses import Response

from . import main as m
from . import spec_center as sc
from .api.dependencies import require_admin
from .app import app
from .audit import (
    BASEHASH,
    BUNDLE,
    acceptance,
    check_source,
    compare,
    comparison_csv,
    csv_data,
    filehash,
    load_json,
    match_models,
    stats,
)
from .core.config import SALES_FILE
from .core.database import db_conn
from .history_clean import (
    baseline,
    clean_month,
    check_unique,
    EVIDENCE as HISTORY_CHECK,
)
from .may_reconcile import (
    same_allocation,
    boundary_duplicates,
    EVIDENCE,
)
from .oweidata import CST, FIELDS, SITE, TARGETS, collect, now

ADMIN = Depends(require_admin)
ROOT = "/api/update-center"
LOCK = threading.Lock()
HALT = threading.Event()
WORKER = None
BASE_MATCH = filehash(SALES_FILE) == BASEHASH


def dump(data):
    return json.dumps(data, ensure_ascii=False)


def add_snapshot(c, s, origin, verification=False):
    month = s["month"]
    state = "暂无数据" if s.get("unpublished") else "失败"
    if s.get("complete"):
        check_source(s, month)
        state = "对照样本" if month == "2026-05" or verification else "待校验"
    if state == "暂无数据":
        # 重复查到空榜只更新状态，保留每次任务日志，避免出现大量重复的空快照。
        old = c.execute(
            "SELECT id FROM ev_snapshots WHERE month=? AND state='暂无数据' AND origin!='随包实测'",
            (month,),
        ).fetchone()
        if old:
            c.execute(
                "UPDATE ev_snapshots SET body=?,origin=?,created=? WHERE id=?",
                (dump(s), origin, now(), old[0]),
            )
            return old[0]
    return c.execute(
        "INSERT INTO ev_snapshots(month,state,origin,created,body) VALUES(?,?,?,?,?)",
        (month, state, origin, now(), dump(s)),
    ).lastrowid


def init_update_db():
    with m.db_conn() as c:
        c.executescript("""
          CREATE TABLE IF NOT EXISTS ev_snapshots(
           id INTEGER PRIMARY KEY, month TEXT, state TEXT, origin TEXT, created TEXT, body TEXT,
           reviewer TEXT,reviewed TEXT,note TEXT);
          CREATE UNIQUE INDEX IF NOT EXISTS ev_auto_unique ON ev_snapshots(month) WHERE state='已入库';
          CREATE TABLE IF NOT EXISTS ev_runs(id INTEGER PRIMARY KEY, kind TEXT, actor TEXT, started TEXT,
           state TEXT, message TEXT, finished TEXT);
          CREATE TABLE IF NOT EXISTS ev_config(id INTEGER PRIMARY KEY, enabled INTEGER, hours INTEGER,
           next_run REAL, october INTEGER, may INTEGER, imported INTEGER DEFAULT 0);
          INSERT OR IGNORE INTO ev_config VALUES(1,0,24,0,NULL,NULL,0);
        """)
        c.execute(
            "UPDATE ev_runs SET state='中断',message='上次运行未完成',finished=? WHERE state='运行中'",
            (now(),),
        )
        if not c.execute("SELECT imported FROM ev_config").fetchone()[0]:
            ids = {}
            for path in sorted(BUNDLE.glob("20??-??.json")):
                s = load_json(path)
                if s["month"] != path.stem:
                    raise RuntimeError("快照月份和文件名不一致")
                ids[path.stem] = add_snapshot(c, s, "随包实测")
            c.execute(
                "UPDATE ev_config SET imported=1,october=?,may=?",
                (ids.get("2026-10"), ids.get("2026-05")),
            )
        c.execute("UPDATE ev_snapshots SET state='已入库' WHERE state='已审核'")
        c.execute("UPDATE ev_snapshots SET state='待校验' WHERE state='待审核'")
        ingest_months(c)
        sc.initialize(c)
    reload_view()


def snapshot(c, idx):
    row = c.execute("SELECT body FROM ev_snapshots WHERE id=?", (idx,)).fetchone()
    return json.loads(row[0]) if row else None


def pair(c):
    config = c.execute("SELECT * FROM ev_config").fetchone()
    return snapshot(c, config["october"]), snapshot(c, config["may"])


def verdict(c):
    oct_data, may = pair(c)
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
        result["allocation_pass"] = BASE_MATCH and same_allocation(may["rows"])
        result["sales_pass"] = (
            result["allocation_pass"]
            and result["sales_equal"] == 609
            and result["retrieved"] == 609
        )
    except (ValueError, KeyError):
        pass
    if not BASE_MATCH:
        result.update(
            exact_pass=False, passed=False, reason="基线文件已更换，需重新校准"
        )
    return result


def advance(month):
    return (pd.Timestamp(month + "-01") + pd.offsets.MonthBegin()).strftime("%Y-%m")


def next_month(c):
    ready = {
        r[0] for r in c.execute("SELECT month FROM ev_snapshots WHERE state='已入库'")
    }
    month = "2026-06"
    while month in ready:
        month = advance(month)
    return month


def ingest_months(c):
    rows = c.execute(
        "SELECT id,month,body,origin FROM ev_snapshots WHERE state='待校验' ORDER BY month,id DESC"
    ).fetchall()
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
        c.execute(
            "UPDATE ev_snapshots SET state=?,reviewer='系统自动校验',reviewed=?,note=? WHERE id=?",
            (state, now(), note, r["id"]),
        )
    return total


def reload_view():
    additions = []
    with m.db_conn() as c:
        for r in c.execute(
            "SELECT month,body FROM ev_snapshots WHERE state='已入库' ORDER BY month"
        ):
            s = json.loads(r[1])
            check_source(s, r[0])
            additions.extend(clean_month(s["rows"]))
        spec_records = sc.active(c)
    m.APPROVED_SPEC_COUNT = len(spec_records)
    m.SPEC_REV = sc.digest([r["fingerprint"] for r in spec_records])[:10]
    if (not additions and not spec_records) or not BASE_MATCH:
        m.EXTENDED = m.RAW_SALES
        return
    frame = pd.DataFrame(additions, columns=m.SALES_COLUMNS)
    frame["month"] = pd.to_datetime(frame.month, format="%Y-%m")
    source = m.RAW_SALES[m.SALES_COLUMNS]
    if additions:
        source = pd.concat([source, frame], ignore_index=True)
    m.EXTENDED = m.annotate(source, m.SPECS, spec_records)


def records(c):
    items = []
    complete_months = set()
    for r in c.execute("SELECT * FROM ev_snapshots ORDER BY month DESC,id DESC"):
        if r["state"] == "暂无数据" and r["month"] in complete_months:
            continue
        if r["state"] in ("暂无数据", "已入库"):
            complete_months.add(r["month"])
        info = dict(r)
        s = json.loads(info.pop("body"))
        items.append({**info, **stats(s)})
    return items


@app.get(ROOT + "/summary")
def summary(user=ADMIN):
    with m.db_conn() as c:
        cfg = dict(c.execute("SELECT * FROM ev_config").fetchone())
        jobs = [
            dict(x)
            for x in c.execute("SELECT * FROM ev_runs ORDER BY id DESC LIMIT 30")
        ]
        items = records(c)
        return dict(
            config=cfg,
            parameters=sc.summary(c),
            gate=verdict(c),
            source=SITE,
            items=items,
            jobs=jobs,
            next_capture=next_month(c),
            policy="自动校验入库",
            busy=LOCK.locked(),
            current=datetime.now(CST).strftime("%Y-%m"),
            versions=m.versions(),
        )


def download(body, name):
    return Response(
        body,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="' + name + '"'},
    )


@app.get(ROOT + "/compare.csv")
def diff_export(mode: str = "rank", user=ADMIN):
    with m.db_conn() as c:
        _, may = pair(c)
    if not may:
        raise HTTPException(409, "暂无五月样本")
    if mode == "release":
        return download(
            (EVIDENCE / "五月84条逐行核验.csv").read_bytes(), "may_review.csv"
        )
    if mode == "model":
        records = match_models(may["rows"])
        return download(
            csv_data(
                [
                    ["原表" + k for k in FIELDS]
                    + ["网页" + k for k in FIELDS]
                    + ["匹配状态"]
                ]
                + records
            ),
            "may_by_model.csv",
        )
    return download(comparison_csv(compare(may["rows"])), "may_by_rank.csv")


@app.get(ROOT + "/snapshots/{idx}")
def export(idx: int, fmt: str = "csv", user=ADMIN):
    with m.db_conn() as c:
        data = snapshot(c, idx)
    if data is None:
        raise HTTPException(404, "快照不存在")
    if fmt == "json":
        return data
    return download(csv_data([FIELDS] + data["rows"]), data["month"] + ".csv")


def sales_job(idx, kind, actor):
    state = "失败"
    message = "任务未完成"
    try:
        with m.db_conn() as c:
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
                with m.db_conn() as db:
                    db.execute(
                        "UPDATE ev_runs SET message=? WHERE id=?",
                        (f"{s['month']} · {s['step']} · {len(s['rows'])} 条", idx),
                    )

            update({"month": month, "step": "正在查询网页", "rows": []})
            s = collect(month, update)
            if s.get("month") != month:
                raise ValueError("返回月份与请求不符")
            with m.db_conn() as c:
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
                        reason = c.execute(
                            "SELECT note FROM ev_snapshots WHERE id=?", (ids[month],)
                        ).fetchone()[0]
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
                with m.db_conn() as c:
                    following = next_month(c)
                if following < cutoff and following > month:
                    months.append(following)
        with m.db_conn() as c:
            if kind == "verify":
                c.execute(
                    "UPDATE ev_config SET october=?,may=?",
                    (ids["2026-10"], ids["2026-05"]),
                )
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
        with m.db_conn() as db:
            db.execute(
                "UPDATE ev_runs SET message=? WHERE id=?",
                (" ".join([v for _, v in outcomes] + [msg]), idx),
            )

    try:
        if kind in ("both", "next", "verify"):
            outcomes.append(sales_job(idx, "next" if kind == "both" else kind, actor))
        if kind in ("full", "transfer"):
            from .full_api import run_full, transfer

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
            with m.db_conn() as c:
                c.execute(
                    "UPDATE ev_runs SET state=?,message=?,finished=? WHERE id=?",
                    (state, message, now(), idx),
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
        with m.db_conn() as c:
            idx = c.execute(
                "INSERT INTO ev_runs(kind,actor,started,state,message) VALUES(?,?,?,'运行中','启动浏览器')",
                (kind, actor, now()),
            ).lastrowid
        if kind == "sweep" or kind == "full":
            sc.STOP_SWEEP.clear()
        threading.Thread(
            target=execute, args=(idx, kind, actor, sid, limit), daemon=True
        ).start()
        return {"id": idx}
    except Exception:
        LOCK.release()
        raise


@app.post(ROOT + "/run/{kind}")
def run(kind: str, sid: str | None = None, limit: int = 8, user=ADMIN):
    res = start(kind, user["username"], sid, limit)
    from .repositories.user_repository import record_audit_log

    record_audit_log(
        actor_id=user["id"],
        actor_username=user["username"],
        action=f"update_center.run.{kind}",
        target_type="ev_run",
        target_id=str(res.get("id", "")),
        result="running",
        detail=f"触发数据更新任务 kind={kind}, sid={sid}, limit={limit}",
    )
    return res


@app.post(ROOT + "/stop-sweep")
def stop_sweep(user=ADMIN):
    with m.db_conn() as c:
        if not c.execute(
            "SELECT 1 FROM ev_runs WHERE state='运行中' AND kind in ('sweep','full')"
        ).fetchone():
            raise HTTPException(409, "没有进行中的目录补采")
    sc.STOP_SWEEP.set()
    from .repositories.user_repository import record_audit_log

    record_audit_log(
        actor_id=user["id"],
        actor_username=user["username"],
        action="update_center.stop_sweep",
        target_type="ev_run",
        target_id="sweep",
        result="stopping",
        detail="请求停止当前目录补采任务",
    )
    return {"message": "当前页面处理完即停止，保留已完成记录"}


@app.patch(ROOT + "/schedule")
def schedule(payload: dict, user=ADMIN):
    enabled, hours = payload.get("enabled"), payload.get("hours")
    if type(enabled) != bool or type(hours) != int or not 24 <= hours <= 8760:
        raise HTTPException(400, "更新周期需为 24 到 8760 之间的整数小时")
    with m.db_conn() as c:
        c.execute(
            "UPDATE ev_config SET enabled=?,hours=?,next_run=?",
            (enabled, hours, time.time() + hours * 3600),
        )
    from .repositories.user_repository import record_audit_log

    record_audit_log(
        actor_id=user["id"],
        actor_username=user["username"],
        action="update_center.schedule",
        target_type="ev_config",
        target_id="1",
        result="updated",
        detail=f"设置定时更新计划：enabled={enabled}, hours={hours}",
    )
    return {"enabled": enabled, "hours": hours}


def tick():
    with m.db_conn() as c:
        cfg = c.execute("SELECT * FROM ev_config").fetchone()
        if not cfg["enabled"] or cfg["next_run"] > time.time() or LOCK.locked():
            return
        c.execute(
            "UPDATE ev_config SET next_run=?", (time.time() + cfg["hours"] * 3600,)
        )
    start("both", "定时任务")


def scheduler():
    import logging

    while not HALT.is_set():
        try:
            tick()
        except Exception:
            logging.exception("定时检查未完成")
        HALT.wait(60)


def start_scheduler():
    global WORKER
    HALT.clear()
    WORKER = threading.Thread(target=scheduler, daemon=True)
    WORKER.start()


def stop_scheduler():
    HALT.set()
    sc.STOP_SWEEP.set()
    if WORKER:
        WORKER.join(timeout=2)


init_update_db()


def published_rows():

    if not BASE_MATCH:
        raise HTTPException(409, "教师工作簿与交付版本不同")
    with m.db_conn() as c:
        added = []
        for month, body in c.execute(
            "SELECT month,body FROM ev_snapshots WHERE state='已入库' ORDER BY month"
        ):
            snap = json.loads(body)
            check_source(snap, month)
            added.extend(clean_month(snap["rows"]))
    return list(baseline()) + added


@app.get(ROOT + "/history.csv")
def history_export(user=ADMIN):
    return download(csv_data([FIELDS] + published_rows()), "validated_history.csv")


@app.get(ROOT + "/nev-history.csv")
def nev_history_export(user=ADMIN):
    """保留七列与全榜位置。依据当前自动更新版实际入模候选筛选，禁止跨版本混读。"""
    current = m.EXTENDED
    keys = list(zip(current.month.dt.strftime("%Y-%m"), current["rank"]))
    original = published_rows()
    if len(keys) != len(original) or any(
        tuple(row[:2]) != key or row[3] != vol
        for row, key, vol in zip(original, keys, current.sales)
    ):
        raise HTTPException(409, "数据版本正在切换，请稍后重新导出")
    selected = [
        r for r, ok in zip(original, current.energy_type.isin(m.NEV_TYPES)) if ok
    ]
    return download(csv_data([FIELDS] + selected), "nev_history.csv")


@app.get(ROOT + "/historical-groups.csv")
def groups_export(user=ADMIN):
    if not BASE_MATCH:
        raise HTTPException(409, "需要原始工作簿")
    return download(
        (HISTORY_CHECK / "53组核验明细.csv").read_bytes(), "historical_groups.csv"
    )


@app.get(ROOT + "/high-sales.csv")
def high_export(user=ADMIN):
    if not BASE_MATCH:
        raise HTTPException(409, "需要原始工作簿")
    return download(
        (HISTORY_CHECK.parent / "high_sales" / "45条高值核验.csv").read_bytes(),
        "high_sales.csv",
    )


@app.get(ROOT + "/six-models.csv")
def six_export(user=ADMIN):
    if not BASE_MATCH:
        raise HTTPException(409, "需要原始工作簿")
    return download(
        (HISTORY_CHECK.parent / "high_sales" / "六车型逐月核验.csv").read_bytes(),
        "six_models.csv",
    )


@app.get(ROOT + "/audited-sales.csv")
def audited_sales_export(user=ADMIN):
    if not BASE_MATCH:
        raise HTTPException(409, "需要原始工作簿")
    return download(
        (HISTORY_CHECK.parent / "high_sales" / "全部销量复核明细.csv").read_bytes(),
        "audited_sales.csv",
    )
