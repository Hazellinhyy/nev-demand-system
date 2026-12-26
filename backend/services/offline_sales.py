"""本机离线更新。只处理由销量采集器打包的单月快照，不访问网络、不覆盖任何原件。"""

from datetime import datetime
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from ..collection.oweidata import CST
from ..collection.sales_package import MAX_PACKAGE_BYTES, PACKAGE_SUFFIX, unpack_snapshot
from ..core import config
from ..core.database import db_conn
from ..repositories import snapshot_repository as snapshots
from ..verification.audit import check_source
from . import market_service as market

_STAGE_LOCK = Lock()


def inbox() -> Path:
    directory = config.UPDATES_DIR / "sales-inbox"
    if directory.is_symlink():
        raise ValueError("离线包目录不能是符号链接")
    directory.mkdir(parents=True, exist_ok=True)
    return directory.absolute()


def _packages(directory: Path) -> list[Path]:
    return sorted(
        path
        for path in directory.glob("*" + PACKAGE_SUFFIX)
        if not path.is_symlink() and path.is_file()
    )


def inbox_signature() -> tuple:
    """只比较目录元数据以便及时发现到件。实际入库仍须完整读包并核验。"""
    items = []
    for path in _packages(inbox()):
        stat = path.stat()
        items.append((str(path), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))
    return tuple(items)


def inventory() -> dict:
    directory = inbox()
    files = [p.name for p in _packages(directory)]
    return {"directory": str(directory), "file_count": len(files), "files": files}


def _read(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("仅支持普通文件")
    with path.open("rb") as source:
        return source.read(MAX_PACKAGE_BYTES + 1)


def stage_package(data: bytes) -> dict:
    """先验证再落盘；文件名完全由服务端生成，临时文件不参与扫描。"""
    snap = unpack_snapshot(data)
    directory = inbox()
    name = f"{snap['month']}-{sha256(data).hexdigest()}{PACKAGE_SUFFIX}"
    target = directory / name
    with _STAGE_LOCK:
        created = not target.exists() and not target.is_symlink()
        if not created:
            if _read(target) != data:
                raise ValueError("同名离线包内容不一致，已保留原文件")
        else:
            file = NamedTemporaryFile(dir=directory, suffix=".part", delete=False)
            temp = Path(file.name)
            try:
                with file:
                    file.write(data)
                temp.replace(target)
            finally:
                temp.unlink(missing_ok=True)
    return {
        "name": name,
        "month": snap["month"],
        "sha256": snap["sha256"],
        "row_count": len(snap["rows"]),
        "created": created,
    }


def _scan(paths: list[Path], cutoff: str) -> dict[str, dict]:
    """同月多份以整月标准行摘要判断，日期和传输文件名不决定发布优先级。"""
    months = {}
    size = 0
    for path in paths:
        data = _read(path)
        size += len(data)
        if size > 32 * 1024 * 1024:
            raise ValueError("目录中的离线包合计超过 32 MiB，请移出已经归档的包后重试")
        try:
            snap = unpack_snapshot(data)
        except ValueError as exc:
            raise ValueError(f"{path.name[:96]} 校验失败，{exc}") from exc
        month = snap["month"]
        if month >= cutoff:
            raise ValueError(f"{month} 超出本次允许更新的月份")
        if month in months and months[month]["sha256"] != snap["sha256"]:
            raise ValueError(f"{month} 存在多份冲突的销量包，请核对来源后重试")
        months[month] = snap
    return months


def _apply(conn, months: dict[str, dict], task_id: int, actor: str) -> tuple[list[str], int]:
    # 与在线更新共享验证对照、边界重复、历史修订、车型唯一性、顺序及正式发布逻辑。
    from . import update_worker as worker

    published = dict(snapshots.list_published_snapshots(conn))
    added = []
    rows = 0
    for month, snap in sorted(months.items()):
        if month in published:
            if published[month].get("sha256") != snap["sha256"]:
                raise ValueError(f"{month} 与已入库销量冲突，不允许覆盖")
            check_source(published[month], month)
            continue
        expected = worker.next_month(conn)
        if month != expected:
            raise ValueError(f"缺少 {expected} 离线包，不能跳月发布 {month}")
        idx = worker.add_snapshot(conn, snap, f"离线包 · {actor}", task_id=task_id)
        rows += worker.ingest_months(conn, snapshot_id=idx)
        record = snapshots.snapshot_record(conn, idx)
        if not record or record["state"] != "已入库":
            reason = record["note"] if record else "缺少当前快照"
            raise ValueError(f"{month} 未通过发布校验，{reason}")
        added.append(month)
    return added, rows


def publish_pending(task_id: int, actor: str, *, cutoff: str | None = None) -> tuple[str, str]:
    """由持有更新锁的任务调用。截止月不含当月，整批成功后才替换可见视图。"""
    from . import update_worker as worker

    try:
        paths = _packages(inbox())
        if not paths:
            return "无变化", "本机暂无离线销量包，保留现有数据。"
        if not market.is_using_teacher():
            raise ValueError("当前基准数据与核验原件不一致")
        months = _scan(paths, cutoff or datetime.now(CST).strftime("%Y-%m"))
        with db_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            added, rows = _apply(conn, months, task_id, actor)
    except ValueError as exc:
        return "异常隔离", f"离线批次未入库，{exc}"[:400]
    except OSError as exc:
        return "失败", f"无法读取本机离线包，请检查目录及权限。{exc}"[:400]

    # 若上次在数据库提交后、内存刷新前中断，重跑同一批也应恢复视图。
    published = dict(market.EXTENDED.published_snapshots)
    refresh = added or any(published.get(m) != s["sha256"] for m, s in months.items())
    if refresh:
        try:
            worker.reload_view()
        except Exception as exc:
            return "失败", f"数据已入库，版本刷新失败。请重跑离线任务或重启服务。{exc}"[:400]
    if not added:
        message = "已恢复最新发布版本。" if refresh else "未重复入库。"
        return "无变化", f"{len(paths)} 个离线包的销量均已存在，{message}"
    return "已入库", f"离线入库 {len(added)} 个月共 {rows} 条，已刷新最新发布版本至 {added[-1]}。"
