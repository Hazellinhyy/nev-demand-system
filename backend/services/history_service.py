"""管理员独立运行历史采集、下载核验材料和投递在售快照。"""

import asyncio
import json
import re
import shutil
import time

from ..collection import autohome as ah
from ..collection.brand_index import fetch_brands
from ..collection.full_catalog import read, walk
from ..collection.oweidata import digest
from ..collection.read_configs import renderer, replay
from ..collection.year_capture import alternatives, collect_config, directory, plan
from ..core.config import UPDATES_DIR
from ..core.database import db_conn
from ..domain.clean_specs import CLEAN, rebuild
from ..domain.param_data import catalog_map, key
from ..domain.teacher_schema import BASE_DIR, dumpjson, year_series
from ..repositories.spec_repository import ensure_catalog_entry, latest_page
from ..repositories.task_repository import pending_full_tasks, save_context
from ..verification.full_report import REPORT, REPORT_DIR, report
from ..verification.history_audit import audit, crosswalk, package, pages
from . import spec_service as sc

STORE = UPDATES_DIR / "full"
FILES = [
    "质量异常.csv",
    "能源证据.csv",
    "示例车系逐月判定.csv",
    "多排名月清单.csv",
    "分阶段覆盖率.json",
    "联网复验摘要.json",
    "修正明细.csv",
    "清洗去向.csv",
    "清洗字段统计.csv",
    "逐车型核验.csv",
    "字段统计.csv",
    "对照源_按教师行序.csv",
    "逐字段状态矩阵.csv",
    "实采参数_教师列.csv",
    "实采来源索引.csv",
    "车型目录.csv",
    "全目录覆盖明细.csv",
    "页面清单.csv",
    "历史存档_教师列.csv",
    "历史存档来源索引.csv",
    "历史包月度清单.csv",
]


def current():
    ref = STORE / "latest.txt"
    if ref.is_file():
        name = ref.read_text(encoding="ascii").strip()
        if re.fullmatch("v[0-9]+", name) and (STORE / name / REPORT).is_file():
            return STORE / name
    return BASE_DIR


def history_overview():
    root = current()
    data = json.loads((root / "facts.json").read_text(encoding="utf8"))
    baseline = (
        data["clean"]
        if root == BASE_DIR
        else json.loads((BASE_DIR / "facts.json").read_text(encoding="utf8"))["clean"]
    )
    resume_task_id = None
    with db_conn() as conn:
        for task in pending_full_tasks(conn):
            context = task["context"]
            workspace = context.get("workspace") if isinstance(context, dict) else None
            if type(workspace) is int and (STORE / "work" / str(workspace)).is_dir():
                resume_task_id = task["id"]
                break
    return dict(
        data=data,
        baseline=baseline,
        files=FILES + ([CLEAN] if root != BASE_DIR else []),
        bundled=root == BASE_DIR,
        resume=resume_task_id is not None,
        resume_task_id=resume_task_id,
    )


def download_path(idx: int):
    """索引只在受控清单内解析。随包证据与更新后的核验数据分别取自各自的目录。"""
    root = current()
    if idx == -1:
        return (REPORT_DIR if root == BASE_DIR else root) / REPORT
    if idx == len(FILES) and root != BASE_DIR:
        return root / CLEAN
    if not 0 <= idx < len(FILES):
        raise IndexError("核验文件不存在")
    filename = FILES[idx]
    if filename.startswith("历史") or filename in (
        "能源证据.csv",
        "示例车系逐月判定.csv",
        "多排名月清单.csv",
        "分阶段覆盖率.json",
        "联网复验摘要.json",
    ):
        return BASE_DIR / filename
    return root / filename


def quality_gate(f, meta, previous):
    issues = []
    # 与已发布报告比较编号覆盖、有效单元格密度和失败率。仅控制是否更新核验展示。
    if f["touched"] < f["series"] or f["stats"].get("停售年款异常"):
        issues.append("停售目录缺页")
    for k in ("directory_ids", "configs"):
        if f[k] < previous[k] * 0.95:
            issues.append("目录或参数规模减少超过5%")
    prev = previous["clean"]
    if meta["rows"] < prev["rows"] * 0.95:
        issues.append("可确认配置减少超过5%")
    if meta["metrics"]["cells"] / max(1, meta["rows"]) < 0.95 * prev["metrics"]["cells"] / max(
        1, prev["rows"]
    ):
        issues.append("每款有效字段减少超过5%")

    def rate(v, kind):
        return v["stats"].get(kind + "异常", 0) / max(v["stats"].get(kind, 0), 1)

    for kind in ("参数页", "品牌报价"):
        if rate(f, kind) > rate(previous, kind) + 0.03:
            issues.append(kind + "失败率升高超过3个百分点")
    return list(dict.fromkeys(issues))


class Pause(Exception):
    pass


def run_full(actor, progress, *, task_id=None, context: dict | None = None):
    """全目录工作区按首个任务编号隔离。同一轮续跑沿用先前逐页文件。"""
    work = STORE / "work"
    if context is None:
        context = {}
    if task_id is not None:
        workspace = context.get("workspace")
        if type(workspace) is not int or workspace <= 0:
            raise ValueError("缺少原核验工作区编号")
        work = work / str(workspace)
    work.mkdir(parents=True, exist_ok=True)
    stop = sc.STOP_SWEEP.is_set

    def checkpoint():
        if stop():
            raise Pause()

    def notice(msg):
        progress(msg)
        if "限制访问" in msg or "访问受限" in msg:
            raise RuntimeError("来源限制访问，已停止。上次报告不变。")

    try:
        checkpoint()
        index = work / "catalogue.json"
        if not index.exists():
            with ah.session() as page:

                def tick(rows):
                    checkpoint()
                    progress("检查公开车系目录 " + rows[-1]["letter"] + " / Z")

                parts = ah.catalogue(page, tick)
            if len(parts) != 26 or any(not x["rows"] for x in parts):
                raise ValueError("车系目录缺页，保留上次报告")
            dumpjson(index, parts)
        catalog = catalog_map(json.loads(index.read_text(encoding="utf8")))
        progress("按字母和品牌查询在售报价，已完成页面将跳过")
        checkpoint()
        asyncio.run(
            fetch_brands(work / "brands2", notify=notice, stop=stop, pause=0.85, retry=True)
        )
        checkpoint()
        if any("error" in read(p) for p in (work / "brands2").glob("?.json.gz")):
            for p in (work / "brands2").glob("?.json.gz"):
                if "error" in read(p):
                    p.unlink()
            raise ValueError("品牌索引缺页，已保留进度")
        # 品牌报价与字母目录有时在不同时间刷新，从实际出现的车系编号补查。
        outside = sorted(
            {
                v[0]
                for f in (work / "brands2").glob("*_*.json.gz")
                for v in read(f).get("rows", [])
                if v[0] not in catalog
            },
            key=int,
        )
        if outside:
            asyncio.run(
                walk(
                    "sale",
                    work / "sale",
                    outside,
                    stop=stop,
                    notify=notice,
                    pause=0.85,
                    retry=True,
                )
            )
            checkpoint()
            parts = json.loads(index.read_text(encoding="utf8"))
            for sid in outside:
                page = read(work / "sale" / (sid + ".json.gz"))
                name = page.get("title", "").split("_")[0].removeprefix("【图】").strip()
                if not name or page.get("error"):
                    raise ValueError("报价页新编号缺少可核对的车系名，保留进度")
                rows = [[sid, name, "", "", ""]]
                parts.append(
                    dict(
                        letter="报价页补录",
                        url=page["url"],
                        at=page["observed"],
                        rows=rows,
                        sha256=digest(rows),
                    )
                )
            dumpjson(index, parts)
            catalog = catalog_map(parts)
        progress("查询停售年款，共 " + str(len(catalog)) + " 个入口")
        asyncio.run(
            walk(
                "sale",
                work / "sale",
                sorted(catalog, key=int),
                pause=0.85,
                stop=stop,
                notify=notice,
                retry=True,
            )
        )
        checkpoint()
        rows = directory(work)
        if not rows:
            raise ValueError("未取得可用的报价目录")
        targets = plan(rows, all_years=True)
        source = work / "pages"
        progress(f"按车系及年款查询参数，共 {len(targets)} 个目标")
        asyncio.run(collect_config(source, targets, pause=0.85, notify=notice, stop=stop))
        checkpoint()
        if any(not (source / f"{k}_{i}.json.gz").exists() for k, i in targets):
            raise ValueError("参数请求未完成，保留进度")
        extra = alternatives(rows, targets, source)
        if extra:
            progress(f"补查同年款的其他配置编号，共 {len(extra)} 个")
            asyncio.run(collect_config(source, extra, pause=0.85, notify=notice, stop=stop))
            checkpoint()
        pending = sorted(source.glob("*.json.gz"))
        dest = work / "replayed"
        dest.mkdir(exist_ok=True)
        with renderer() as render:
            for n, p in enumerate(pending, 1):
                checkpoint()
                if n % 25 == 1:
                    progress(f"浏览器读取参数 {n}/{len(pending)}")
                previous = dest / p.name
                if previous.is_file():
                    if read(previous).get("html_sha256") == read(p).get("html_sha256"):
                        continue
                    previous.unlink()
                try:
                    replay(p, dest, render)
                except Exception as exc:
                    with (work / "replay-errors.log").open("a", encoding="utf8") as f:
                        f.write(p.name + " " + str(exc)[:180] + "\n")
        checkpoint()
        new = STORE / ("v" + str(time.time_ns()))
        progress("归档本次原站提取物")
        package(work, new)
        checkpoint()
        audit(new, new, progress, include_sample=False)
        f = crosswalk(new)
        if not f["configs"] or not f["coverage"]["网页参数"]:
            raise ValueError("未取得可核对的网页参数，保留上次报告")
        checkpoint()
        meta = rebuild(new)
        previous = json.loads((current() / "facts.json").read_text(encoding="utf8"))
        problems = quality_gate(f, meta, previous)
        if problems:
            dumpjson(new / "未通过原因.json", problems)
            raise ValueError(
                "核验未通过，旧报告和主表未变。"
                + "、".join(problems)
                + f"。详情 {new.name}，可续跑。"
            )
        report(new, new / REPORT)
        tmp = STORE / "latest.tmp"
        tmp.write_text(new.name, encoding="ascii")
        checkpoint()
        tmp.replace(STORE / "latest.txt")
        if (source / "failures.jsonl").exists():
            shutil.copyfile(source / "failures.jsonl", new / "failures.jsonl")
        failures = sum(v for k, v in f["stats"].items() if k.endswith("异常"))
        if task_id is not None:
            context["release"] = new.name
            if not failures:
                with db_conn() as conn:
                    save_context(conn, task_id, context)
        if not failures:
            shutil.rmtree(work, ignore_errors=True)
        return (
            "部分失败" if failures else "已完成",
            f"历史核验已更新。{f['configs']} 个网页配置，{failures} 页异常。详见报告和页面清单。",
        )
    except Pause:
        return "已停止", "已暂停，下次点击全目录核验继续本轮。上次报告不变。"


def active_pages(root):
    """仅接受同一车系在售目录与原站在售参数页的交集。拒绝停售、跨车系、同号异名。"""
    import csv

    catalog = catalog_map(json.loads((root / "catalogue.json").read_text(encoding="utf8")))
    active = {}
    blocked = set()
    # 旧编号可能在新页面被重新命名，防止作为全新配置混入。
    with (BASE_DIR / "清洗去向.csv").open(encoding="utf-8-sig", newline="") as f:
        blocked.update(r["配置编号"] for r in csv.DictReader(f) if r["配置编号"])
    with (root / "车型目录.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = csv.reader(f)
        next(rows)
        for sid, i, n, p, status, u in rows:
            if status != "在售" or i in active:
                blocked.add(i)
            else:
                active[i] = (sid, key(n))
    for kind, tag, d in pages(root):
        if kind != "pages" or not tag.startswith("series_") or "rows" not in d:
            continue
        sid = tag.split("_")[1]
        if sid not in catalog:
            continue
        name = catalog[sid][1]
        specs = []
        which = []
        for j, i in enumerate(d["ids"], 1):
            full = d["rows"][0][j]
            prefix, year, trim = year_series(full)
            if (
                i in blocked
                or not year
                or key(prefix) != key(name)
                or active.get(i) != (sid, key(full))
            ):
                continue
            specs.append([i, trim])
            which.append(j)
        if not specs or len({s[0] for s in specs}) != len(specs):
            continue
        result = dict(
            catalog_source="public_series",
            series_id=sid,
            name=name,
            specs=specs,
            values=[[r[0]] + [r[j] for j in which] for r in d["rows"][1:]],
            url=d["url"],
            year=None,
            observed=d["observed"],
            http=200,
            html_sha256=d["html_sha256"],
        )
        result["sha256"] = digest(result)
        yield result


def transfer(actor, progress, *, task_id, release):
    if release == BASE_DIR.name:
        root = BASE_DIR
    elif re.fullmatch("v[0-9]+", release) and (STORE / release / REPORT).is_file():
        root = STORE / release
    else:
        raise ValueError("原核验版本不可用，请检查归档")
    progress("仅筛选在售目录与参数页同车系、同编号且同名的配置")
    total = added = 0
    with db_conn() as c:
        for pg in active_pages(root):
            last = latest_page(c, pg["series_id"])
            if last and last["ts"] >= pg["observed"]:
                continue
            values = sc.shape(pg)
            if not values[4]:
                continue
            ensure_catalog_entry(c, pg["series_id"], pg["name"])
            added += sc.stage(c, values, actor, task_id=task_id)
            total += 1
    return (
        "已完成",
        f"筛选到 {total} 个包含新增候选的车系，新增并自动校验 {added} 份快照。旧款参数不重复写入。",
    )
