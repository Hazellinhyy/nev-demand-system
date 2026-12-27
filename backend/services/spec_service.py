"""参数更新、自动校验与合并导出。历史对照只读，只有符合要求的在售配置可更新。"""

import json
import threading
from collections import Counter
from datetime import datetime, timedelta
from functools import lru_cache

from fastapi import HTTPException

from ..collection import autohome as ah
from ..collection.oweidata import CST, digest, now
from ..core.database import db_conn
from ..core.files import file_sha256
from ..domain.param_data import (
    HEAD,
    catalog_map,
    classify,
    compare_row,
    compatible,
    key,
    load_fixture,
    project,
)
from ..domain.teacher_schema import BASE_DIR, compact, jsonlines
from ..repositories import spec_repository as specs
from ..repositories.snapshot_repository import get_active_autohome_specs as active
from ..repositories.snapshot_repository import latest_sales_rows
from ..repositories.task_repository import require_task_run, save_completed
from . import market_service as market

LIMIT = 8
STOP_SWEEP = threading.Event()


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
        compact(data),
    )


@lru_cache(maxsize=1)
def fixtures():
    return tuple(shape(d) for d in load_fixture("current"))


def index_catalogue(c, parts):
    catalog = catalog_map(parts)
    if not catalog:
        raise ValueError("目录为空，不替换上次记录")
    synced = max(d["at"] for d in parts if d["rows"])
    specs.upsert_catalog(c, catalog.values(), synced)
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
        if status != "新增候选" or groups[ident] != 1 or codes[code] != 1 or not code.isdigit():
            problems.append(code + " " + (status if status != "新增候选" else "身份重复"))
            continue
        conflict = specs.matching_specs(c, code, ident)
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
        specs.save_spec(c, code, rec["series_id"], ident, compact(rec), idx)
        applied += 1
    status = (
        ("部分入库" if applied else "异常隔离") if problems else ("已入库" if applied else "仅对照")
    )
    note = f"入库 {applied}，主表同款 {same}，异常 {len(problems)}" + (
        "。" + "、".join(problems) if problems else ""
    )
    specs.review_page(c, idx, status, applied, len(problems), same, now(), note)
    return status


def stage(c, values, actor, *, task_id=None):
    return _stage_page(c, values, actor, task_id=task_id)[0]


def _stage_page(c, values, actor, *, task_id=None):
    """记录是否新增快照及其实际审核结论。重复页继承上次审核结果。"""
    sid, name, ts, count, new, same, issue, checksum, body = values
    last = specs.latest_page(c, sid)
    if last and last["ts"] > ts:
        return 0, last["status"]
    specs.mark_checked(c, sid, ts)
    if last and last["fingerprint"] == checksum:
        return 0, last["status"]
    page = json.loads(body)
    if page["series_id"] != sid or page["name"] != name:
        raise ValueError("快照车系不符")
    idx = specs.add_page(c, values, actor, task_id)
    return 1, accept_page(c, idx, page)


def initialize(c):
    if specs.seed_version(c) < 2:
        data = BASE_DIR / "在售配置快照.jsonl.gz"
        if (
            file_sha256(data)
            != (BASE_DIR / "在售配置快照.sha256").read_text(encoding="ascii").strip()
        ):
            raise ValueError("在售增量摘要不符")
        index_catalogue(c, json.loads((BASE_DIR / "catalogue.json").read_text(encoding="utf8")))
        # 同一车系只导入最新实测快照，防止早期样本被叠加两次。
        daily = {r[0]: r for r in fixtures()}
        for pg in jsonlines(data):
            sid = pg["series_id"]
            prior = daily.pop(sid, None)
            if prior and prior[2] >= pg["observed"]:
                values = prior
            else:
                values = shape(pg)
            specs.ensure_catalog_entry(c, sid, values[1])
            stage(c, values, "随包实测")
        for values in daily.values():
            stage(c, values, "随包实测")
        for row in specs.pending_pages(c):
            accept_page(c, row[0], json.loads(row[1]))
        specs.finish_seed(c, load_fixture("ui_check")["failed"])


def summary(c):
    entries = specs.latest_pages(c)
    return dict(
        **specs.catalog_stats(c),
        items=entries,
        columns=len(HEAD),
        rows=sum(x["n"] for x in entries),
        sweep_count=len(plan(c, None, None, datetime.now(CST) - timedelta(days=1))),
        issues=sum(x["issue"] for x in entries),
        flagged_pages=sum(x.get("status") == "异常隔离" for x in entries),
        checked=len(entries),
    )


def plan(c, limit, sid, skip_since=None):
    if sid:
        return [str(sid)]
    # 优先处理最新榜单中的车型，再覆盖教师表，最后覆盖其余有公开指导价的车系。
    ranking = {key(r[2]): r[1] for r in latest_sales_rows(c)}
    old = {key(v) for v in market.SPECS.base_name}
    pool = []
    for r in specs.catalog_entries(c):
        name = key(r["name"])
        if "万" not in r["price"] and name not in ranking:
            continue
        if skip_since and r["checked"] and datetime.fromisoformat(r["checked"]) >= skip_since:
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


def run(actor, progress, sid=None, limit: int | None = LIMIT, catalog_only=False, *, task_id=None):
    sweep = limit is None
    completed = []
    with db_conn() as c:
        last = specs.last_sync(c)
        if task_id is not None and not catalog_only:
            task = require_task_run(c, task_id)
            if task.targets is None:
                raise ValueError("采集目标记录缺失，请重新指定参数")
            completed = task.completed
            done = set(completed)
            targets = [t for t in task.targets if t not in done]
            if not targets and completed:
                return "无变化", "本批目标已全部完成"
        else:
            targets = None
    with ah.session() as page:
        if catalog_only or (
            not sid and datetime.now(CST) - datetime.fromisoformat(last) > timedelta(days=7)
        ):
            parts = ah.catalogue(
                page, lambda p: progress("检查汽车之家目录 " + p[-1]["letter"] + " / Z")
            )
            if len(parts) != 26 or any(not p["rows"] for p in parts):
                raise RuntimeError("目录未能完整读取，保留上次目录。可指定车系重试。")
            with db_conn() as c:
                total = index_catalogue(c, parts)
            if catalog_only:
                return (
                    "已完成",
                    f"汽车之家目录已同步 {total} 个车系编号，参数需逐批核验。",
                )
        if targets is None:
            with db_conn() as c:
                targets = plan(
                    c, limit, sid, datetime.now(CST) - timedelta(days=1) if sweep else None
                )
        if not targets:
            if sweep:
                return "无变化", "过去 24 小时已尝试全部候选车系。可单独重试异常编号。"
            raise ValueError("暂无可用目录")
        changed = failed = quantity = 0
        partial = isolated = 0
        review_targets = []
        last_error = ""
        consecutive = i = 0
        for i, target in enumerate(targets, 1):
            if sweep:
                if STOP_SWEEP.is_set():
                    break
                if i > 1 and (i - 1) % 20 == 0:
                    progress(f"已尝试 {i - 1}/{len(targets)} 个车系，休息 30 秒")
                    if STOP_SWEEP.wait(30):
                        break
            progress(f"汽车之家 · {i}/{len(targets)} · 车系 {target} · 已读取 {quantity} 款")
            try:
                capture = ah.fetch(page, target)
                if str(capture["series_id"]) != str(target):
                    raise ValueError("返回车系与请求不符")
                values = shape(capture)
                with db_conn() as c:
                    staged, status = _stage_page(c, values, actor, task_id=task_id)
                    complete = status in ("已入库", "仅对照")
                    if complete and task_id is not None:
                        save_completed(c, task_id, [*completed, target])
                if complete:
                    completed.append(target)
                else:
                    if len(review_targets) < 5:
                        review_targets.append(target)
                    if status == "部分入库":
                        partial += 1
                    else:
                        isolated += 1
                changed += staged
                quantity += len(capture["specs"])
                consecutive = 0
            except Exception as exc:
                last_error = str(exc).partition("\n")[0][:140]
                with db_conn() as c:
                    specs.mark_checked(c, target, now(), last_error)
                failed += 1
                consecutive += 1
                if isinstance(exc, ah.Restricted) or consecutive >= 3:
                    break
    state = (
        ("部分失败" if quantity else "失败") if failed else ("有新快照" if changed else "无变化")
    )
    message = f"已自动校验。汽车之家已读 {quantity} 个配置，{changed} 个车系有新快照。" + (
        f"{failed} 个车系读取异常，{last_error}。" if failed else ""
    )
    if partial or isolated:
        # 读取到了网页不代表校验通过，续跑时只排除真正完成的车系。
        state = "部分失败" if completed or partial or failed else "异常隔离"
        examples = "、".join(review_targets) + ("等" if partial + isolated > 5 else "")
        message += (
            f"本次 {partial} 个车系部分入库，{isolated} 个车系异常隔离。"
            f"请核对车系 {examples} 的配置快照。"
        )
    if sweep and STOP_SWEEP.is_set():
        return "已停止", message + " 已保留完成的快照。"
    if failed and i < len(targets):
        message += f" 为保护数据已暂停，剩余 {len(targets) - i} 个车系未访问。"
    return state, message


def search_catalog(q: str):
    with db_conn() as c:
        return specs.search_catalog(c, q)


def page_for(c, idx):
    row = specs.page_by_id(c, idx)
    if row is None:
        raise HTTPException(404, "配置快照不存在")
    return row, json.loads(row["body"])


def paged_summary(q: str, status: str, page: int, size: int):
    page = max(1, int(page))
    size = max(1, min(100, int(size)))
    with db_conn() as c:
        all_items = specs.latest_pages(c)
        approved = specs.active_count(c)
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
        "approved_specs": approved,
        "items": page_items,
    }


def page_detail(idx: int):
    with db_conn() as c:
        row, pg = page_for(c, idx)
    items = [{**r, "result": compare_row(r)} for r in project(pg)]
    return dict(
        id=row["id"],
        task_id=row["task_id"],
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


def export_specs(scope: str = "validated", idx: int = 0) -> bytes:
    with db_conn() as c:
        if scope == "page":
            _, pg = page_for(c, idx)
            rows = list(project(pg))
        elif scope in ("approved", "validated"):
            rows = active(c)
        elif scope == "captured":
            rows = [item for pg in specs.iter_latest_bodies(c) for item in project(pg)]
        else:
            raise HTTPException(400, "未知导出范围")
    return compatible(rows, scope in ("approved", "validated"))
