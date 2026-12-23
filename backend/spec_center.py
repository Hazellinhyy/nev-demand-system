"""参数更新、自动校验与合并导出。历史对照只读，只有符合要求的在售配置可更新。"""

import json
import threading
from collections import Counter
from datetime import datetime, timedelta
from functools import lru_cache

from fastapi import Depends, HTTPException
from fastapi.responses import Response

from . import autohome as ah
from . import main as m
from .api.dependencies import require_admin
from .app import app as api
from .oweidata import CST, digest, now
from .param_data import (
    HEAD,
    catalog_map,
    classify,
    compare_row,
    compatible,
    key,
    load_fixture,
    project,
)

ROOT = "/api/update-center/autohome"
ADMIN = Depends(require_admin)
LIMIT = 8
STOP_SWEEP = threading.Event()


def encode(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def shape(data):
    items = list(project(data))
    if data["year"] or not items:
        raise ValueError("历史年款或空页禁止作为在售数据入库")
    counts = Counter(classify(i)[0] for i in items)
    return (
        data["series_id"],
        data["name"],
        data["observed"],
        len(items),
        counts["新增候选"],
        counts["主表同款"],
        counts["字段缺失"] + counts["身份冲突"] + counts["主表重名"],
        digest(sorted([i["fingerprint"] for i in items])),
        encode(data),
    )


@lru_cache(maxsize=1)
def fixtures():
    return tuple(shape(d) for d in load_fixture("current"))


def index_catalogue(c, parts):
    catalog = catalog_map(parts)
    if not catalog:
        raise ValueError("目录为空，不替换上次记录")
    c.executemany(
        """INSERT INTO ah_catalog(sid,name,brand,maker,price) VALUES(?,?,?,?,?)
        ON CONFLICT(sid) DO UPDATE SET name=excluded.name,brand=excluded.brand,
        maker=excluded.maker,price=excluded.price""",
        catalog.values(),
    )
    c.execute(
        "UPDATE ah_meta SET synced=?", (max(d["at"] for d in parts if d["rows"]),)
    )
    return len(catalog)


def accept_page(c, idx, pg):
    if pg["year"] or pg.get("http") != 200:
        raise ValueError("只接收成功返回的在售快照")
    records = list(project(pg))
    groups = Counter(key(r["fields"]["车型"]) for r in records)
    codes = Counter(r["spec_id"] for r in records)
    applied = same = 0
    problems = []
    for rec in records:
        ident = key(rec["fields"]["车型"])
        code = rec["spec_id"]
        status = classify(rec)[0]
        if status == "主表同款":
            same += 1
            continue
        if (
            status != "新增候选"
            or groups[ident] != 1
            or codes[code] != 1
            or not code.isdigit()
        ):
            problems.append(
                code + " " + (status if status != "新增候选" else "身份重复")
            )
            continue
        conflict = c.execute(
            "SELECT * FROM ah_active WHERE specid=? OR identity=?", (code, ident)
        ).fetchall()
        if any(
            z["specid"] != code
            or z["sid"] != rec["series_id"]
            or z["identity"] != ident
            or any(
                json.loads(z["record"])["fields"][k] != rec["fields"][k]
                for k in ("厂商", "能源类型")
            )
            for z in conflict
        ):
            problems.append(code + " 已有记录身份不符")
            continue
        c.execute(
            """INSERT INTO ah_active VALUES(?,?,?,?,?) ON CONFLICT(specid) DO UPDATE SET record=excluded.record,ref=excluded.ref""",
            (code, rec["series_id"], ident, encode(rec), idx),
        )
        applied += 1
    status = (
        ("部分入库" if applied else "异常隔离")
        if problems
        else ("已入库" if applied else "仅对照")
    )
    note = f"入库 {applied}，主表同款 {same}，异常 {len(problems)}" + (
        "。" + "、".join(problems) if problems else ""
    )
    c.execute(
        "UPDATE ah_pages SET status=?,added=?,issue=?,matched=?,reviewer='系统自动校验',reviewed=?,note=? WHERE id=?",
        (status, applied, len(problems), same, now(), note, idx),
    )
    return applied


def stage(c, values, actor):
    sid, name, ts, count, new, same, issue, checksum, body = values
    last = c.execute(
        "SELECT ts,fingerprint FROM ah_pages WHERE sid=? ORDER BY id DESC LIMIT 1",
        (sid,),
    ).fetchone()
    if last and last["ts"] > ts:
        return 0
    c.execute("UPDATE ah_catalog SET checked=?,problem=NULL WHERE sid=?", (ts, sid))
    if last and last["fingerprint"] == checksum:
        return 0
    page = json.loads(body)
    if page["series_id"] != sid or page["name"] != name:
        raise ValueError("快照车系不符")
    idx = c.execute(
        """INSERT INTO ah_pages(sid,name,ts,n,added,matched,issue,fingerprint,body,actor,status)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (*values, actor, "校验中"),
    ).lastrowid
    accept_page(c, idx, page)
    return 1


def initialize(c):
    c.executescript("""
      CREATE TABLE IF NOT EXISTS ah_catalog(sid TEXT PRIMARY KEY,name TEXT,brand TEXT,maker TEXT,price TEXT,checked TEXT,problem TEXT);
      CREATE TABLE IF NOT EXISTS ah_pages(id INTEGER PRIMARY KEY,sid TEXT,name TEXT,ts TEXT,n INTEGER,added INTEGER,
        matched INTEGER,issue INTEGER,fingerprint TEXT,body TEXT,actor TEXT,status TEXT,reviewer TEXT,reviewed TEXT,note TEXT);
      CREATE INDEX IF NOT EXISTS ah_page_idx ON ah_pages(sid,id);
      CREATE TABLE IF NOT EXISTS ah_active(specid TEXT PRIMARY KEY,sid TEXT,identity TEXT UNIQUE,record TEXT,ref INTEGER);
      CREATE TABLE IF NOT EXISTS ah_meta(id INTEGER PRIMARY KEY,synced TEXT,seeded INTEGER);
      INSERT OR IGNORE INTO ah_meta VALUES(1,'',0);
    """)
    seed = c.execute("SELECT seeded FROM ah_meta").fetchone()[0]
    if seed < 2:
        from .teacher_schema import BASE_DIR, jsonlines
        import hashlib

        data = BASE_DIR / "在售配置快照.jsonl.gz"
        if (
            hashlib.sha256(data.read_bytes()).hexdigest()
            != (BASE_DIR / "在售配置快照.sha256").read_text(encoding="ascii").strip()
        ):
            raise ValueError("在售增量摘要不符")
        index_catalogue(
            c, json.loads((BASE_DIR / "catalogue.json").read_text(encoding="utf8"))
        )
        # 同一车系只导入最新实测快照，防止早期样本被叠加两次。
        daily = {r[0]: r for r in fixtures()}
        for pg in jsonlines(data):
            sid = pg["series_id"]
            prior = daily.pop(sid, None)
            if prior and prior[2] >= pg["observed"]:
                values = prior
            else:
                values = shape(pg)
            c.execute(
                "INSERT OR IGNORE INTO ah_catalog(sid,name,brand,maker,price) VALUES(?,?,?,?,?)",
                (sid, values[1], "", "", ""),
            )
            stage(c, values, "随包实测")
        for values in daily.values():
            stage(c, values, "随包实测")
        for row in c.execute(
            "SELECT id,body FROM ah_pages WHERE status='待审核' AND id IN (SELECT MAX(id) FROM ah_pages GROUP BY sid)"
        ).fetchall():
            accept_page(c, row[0], json.loads(row[1]))
        for item in load_fixture("ui_check")["failed"]:
            c.execute(
                "UPDATE ah_catalog SET checked=?,problem=? WHERE sid=? AND checked IS NULL",
                (item["checked"], item["problem"], item["sid"]),
            )
        c.execute("UPDATE ah_meta SET seeded=2")


def active(c):
    return [
        json.loads(r[0])
        for r in c.execute("SELECT record FROM ah_active ORDER BY specid")
    ]


def latest(c):
    return [
        dict(r)
        for r in c.execute("""SELECT p.id,p.sid,p.name,p.ts,p.n,p.added,p.matched,p.issue,
           p.actor,p.status,p.reviewer,p.reviewed,p.note,c.checked,c.problem FROM ah_pages p
           LEFT JOIN ah_catalog c ON c.sid=p.sid
           WHERE p.id IN (SELECT MAX(id) FROM ah_pages GROUP BY sid) ORDER BY p.id DESC""")
    ]


def summary(c):
    entries = latest(c)
    total, candidates = c.execute(
        "SELECT COUNT(*),SUM(price LIKE '%万%') FROM ah_catalog"
    ).fetchone()
    return dict(
        items=entries,
        catalog=total,
        priced=candidates,
        columns=len(HEAD),
        active=c.execute("SELECT COUNT(*) FROM ah_active").fetchone()[0],
        last_catalog=c.execute("SELECT synced FROM ah_meta").fetchone()[0],
        rows=sum(x["n"] for x in entries),
        sweep_count=len(plan(c, None, None, datetime.now(CST) - timedelta(days=1))),
        issues=sum(x["issue"] for x in entries),
        checked=len(entries),
        errors=[
            dict(x)
            for x in c.execute(
                "SELECT sid,name,problem,checked FROM ah_catalog WHERE problem IS NOT NULL ORDER BY checked DESC LIMIT 12"
            )
        ],
    )


def plan(c, limit, sid, skip_since=None):
    if sid:
        return [str(sid)]
    # 优先处理最新榜单中的车型，再覆盖教师表，最后覆盖其余有公开指导价的车系。
    rank = c.execute(
        "SELECT body FROM ev_snapshots WHERE state IN ('已入库','已审核') ORDER BY month DESC,id DESC LIMIT 1"
    ).fetchone()
    ranking = {key(r[2]): r[1] for r in json.loads(rank[0])["rows"]} if rank else {}
    old = {key(v) for v in m.SPECS.base_name}
    pool = []
    for r in c.execute("SELECT * FROM ah_catalog"):
        name = key(r["name"])
        if "万" not in r["price"] and name not in ranking:
            continue
        if (
            skip_since
            and r["checked"]
            and datetime.fromisoformat(r["checked"]) >= skip_since
        ):
            continue
        pool.append(
            (
                r["checked"] or "",
                "万" not in r["price"],
                ranking.get(name, 2000 if name in old else 4000),
                int(r["sid"]),
            )
        )
    return [str(x[-1]) for x in sorted(pool)[:limit]]


def run(actor, progress, sid=None, limit=LIMIT, catalog_only=False):
    with m.db_conn() as c:
        last = c.execute("SELECT synced FROM ah_meta").fetchone()[0]
    with ah.session() as page:
        if catalog_only or (
            not sid
            and datetime.now(CST) - datetime.fromisoformat(last) > timedelta(days=7)
        ):
            parts = ah.catalogue(
                page, lambda p: progress("检查汽车之家目录 " + p[-1]["letter"] + " / Z")
            )
            if len(parts) != 26 or any(not p["rows"] for p in parts):
                raise RuntimeError("目录未能完整读取，保留上次目录。可指定车系重试。")
            with m.db_conn() as c:
                total = index_catalogue(c, parts)
            if catalog_only:
                return (
                    "已完成",
                    f"汽车之家目录已同步 {total} 个车系编号，参数需逐批核验。",
                )
        sweep = limit is None
        with m.db_conn() as c:
            targets = plan(
                c, limit, sid, datetime.now(CST) - timedelta(days=1) if sweep else None
            )
        if not targets:
            if sweep:
                return "无变化", "过去 24 小时已尝试全部候选车系。可单独重试异常编号。"
            raise ValueError("暂无可用目录")
        changed = failed = quantity = 0
        last_error = ""
        consecutive = 0
        for i, target in enumerate(targets, 1):
            if sweep:
                if STOP_SWEEP.is_set():
                    break
                if i > 1 and (i - 1) % 20 == 0:
                    progress(f"已尝试 {i - 1}/{len(targets)} 个车系，休息 30 秒")
                    if STOP_SWEEP.wait(30):
                        break
            progress(
                f"汽车之家 · {i}/{len(targets)} · 车系 {target} · 已读取 {quantity} 款"
            )
            try:
                capture = ah.fetch(page, target)
                if str(capture["series_id"]) != str(target):
                    raise ValueError("返回车系与请求不符")
                values = shape(capture)
                with m.db_conn() as c:
                    changed += stage(c, values, actor)
                quantity += len(capture["specs"])
                consecutive = 0
            except Exception as exc:
                last_error = str(exc).partition("\n")[0][:140]
                with m.db_conn() as c:
                    c.execute(
                        "UPDATE ah_catalog SET checked=?,problem=? WHERE sid=?",
                        (now(), last_error, target),
                    )
                failed += 1
                consecutive += 1
                if isinstance(exc, ah.Restricted) or consecutive >= 3:
                    break
    state = (
        ("部分失败" if quantity else "失败")
        if failed
        else ("有新快照" if changed else "无变化")
    )
    message = (
        f"已自动校验。汽车之家已读 {quantity} 个配置，{changed} 个车系有新快照。"
        + (f"{failed} 个车系读取异常，{last_error}" if failed else "")
    )
    if sweep and STOP_SWEEP.is_set():
        return "已停止", message + " 已保留完成的快照。"
    if failed and i < len(targets):
        message += f" 为保护数据已暂停，剩余 {len(targets) - i} 个车系未访问。"
    return state, message


@api.get(ROOT + "/search")
def find(q: str = "", user=ADMIN):
    with m.db_conn() as c:
        expr = "%" + q.strip()[:60] + "%"
        return [
            dict(r)
            for r in c.execute(
                """SELECT sid,name,brand,maker,price FROM ah_catalog
                 WHERE name LIKE ? OR sid=? OR brand LIKE ? ORDER BY (sid=?) DESC,(name=?) DESC,(price!='') DESC,sid DESC LIMIT 40""",
                (expr, q, expr, q, q),
            )
        ]


def page_for(c, idx):
    row = c.execute("SELECT * FROM ah_pages WHERE id=?", (idx,)).fetchone()
    if row is None:
        raise HTTPException(404, "配置快照不存在")
    return row, json.loads(row["body"])


@api.get(ROOT + "/summary")
def autohome_summary_paged(
    q: str = "",
    status: str = "",
    page: int = 1,
    size: int = 12,
    user=ADMIN,
):
    page = max(1, int(page))
    size = max(1, min(100, int(size)))
    with m.db_conn() as c:
        s = summary(c)
    all_items = s.get("items", [])
    q_clean = q.strip().lower()
    filtered = [
        x
        for x in all_items
        if (
            not q_clean
            or q_clean in str(x.get("name", "")).lower()
            or q_clean in str(x.get("sid", "")).lower()
        )
        and (not status or x.get("status") == status)
    ]
    start_idx = (page - 1) * size
    page_items = [
        {
            **it,
            "total": it.get("n", 0),
            "exact": it.get("matched", 0),
            "changed": it.get("issue", 0),
        }
        for it in filtered[start_idx : start_idx + size]
    ]
    return {
        "page": page,
        "size": size,
        "filtered": len(filtered),
        "approved_specs": s.get("active", 0),
        "items": page_items,
    }


@api.get(ROOT + "/pages/{idx}")
def show(idx: int, user=ADMIN):
    with m.db_conn() as c:
        row, pg = page_for(c, idx)
    items = [{**r, "result": compare_row(r)} for r in project(pg)]
    return dict(
        id=row["id"],
        sid=row["sid"],
        name=row["name"],
        ts=row["ts"],
        total=row["n"],
        added=row["added"],
        matched=row["matched"],
        issue=row["issue"],
        note=row["note"],
        url=pg["url"],
        sha256=pg["sha256"],
        at=pg["observed"],
        status=row["status"],
        items=items,
    )


@api.get(ROOT + "/export")
def export(
    scope: str = "validated",
    idx: int = 0,
    page_id: int = 0,
    user=ADMIN,
):
    target_idx = idx or page_id
    with m.db_conn() as c:
        if scope == "page":
            _, pg = page_for(c, target_idx)
            rows = list(project(pg))
        elif scope in ("approved", "validated"):
            rows = active(c)
        elif scope == "captured":
            rows = [
                i
                for r in c.execute(
                    "SELECT body FROM ah_pages WHERE id IN (SELECT MAX(id) FROM ah_pages GROUP BY sid) ORDER BY id"
                )
                for i in project(json.loads(r[0]))
            ]
        else:
            raise HTTPException(400, "未知导出范围")
    return Response(
        compatible(rows, scope in ("approved", "validated")),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="autohome_{scope}.csv"'},
    )
