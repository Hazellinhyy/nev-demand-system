"""本机离线更新。只处理由销量采集器打包的单月快照，不访问网络、不覆盖任何原件。"""

import errno
import logging
import os
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from ..collection.oweidata import CST
from ..collection.sales_package import (
    list_packages,
    read_package,
    receive_package,
    recover_uploads,
    unpack_snapshot,
)
from ..core import config
from ..core.database import db_conn
from ..repositories import snapshot_repository as snapshots
from ..verification.audit import check_source
from . import market_service as market
from . import sales_publication as publication

FEED_DIR = "NEV_SALES_FEED_DIR"


def inbox() -> Path:
    directory = config.UPDATES_DIR / "sales-inbox"
    if directory.is_symlink():
        raise ValueError("离线包目录不能是符号链接")
    directory.mkdir(parents=True, exist_ok=True)
    return directory.absolute()


def recover_web_uploads() -> None:
    """在调度器启动前检查收件目录。故障不应阻止读取已发布的市场版本。"""
    try:
        if not (config.UPDATES_DIR / "sales-inbox").exists():
            return
        directory = inbox()
        with db_conn() as conn:
            recover_uploads(
                directory, lambda month, detail: snapshots.has_upload_receipt(conn, month, detail)
            )
    except Exception:
        logging.exception("暂存月包恢复未完成，请检查收件目录与审计记录后重启服务")


def _feed(local: Path) -> tuple[list[Path], dict | None]:
    """部署者显式指定的只读月包目录。可移动设备未连接时仍可处理本机收件。"""
    value = os.environ.get(FEED_DIR, "")
    if not value:
        return [], None
    directory = Path(value)
    info = {"directory": str(directory), "files": [], "file_count": 0}
    try:
        if (
            not directory.is_absolute()
            or value.startswith(("//", "\\\\"))
            or directory.is_symlink()
        ):
            raise ValueError("请使用本机的绝对目录，不支持网络路径或符号链接。")
        if directory.samefile(local):
            raise ValueError("外部月包目录与本机收件目录相同，请选择独立目录。")
        files = list_packages(directory, external=True)
    except ValueError as exc:
        return [], {**info, "state": "error", "message": str(exc)}
    except OSError as exc:
        # 未接入的可移动盘在 Windows 上也可能返回驱动器不存在或设备未就绪。
        if exc.errno in {errno.ENOENT, errno.ENODEV, errno.ENXIO} or getattr(
            exc, "winerror", None
        ) in {15, 21}:
            return [], {
                **info,
                "state": "missing",
                "message": "目录尚未接入，连接设备后会再次检查。",
            }
        return [], {**info, "state": "error", "message": "无法读取外部目录，请检查路径和权限。"}
    return files, {
        **info,
        "state": "ready",
        "files": [p.name for p in files],
        "file_count": len(files),
    }


def _pending() -> tuple[Path, list[Path]]:
    local = inbox()
    extra, feed = _feed(local)
    if feed and feed["state"] == "error":
        raise ValueError(feed["message"])
    return local, list_packages(local) + extra


def inbox_signature() -> tuple:
    """只比较目录元数据以便及时发现到件。实际入库仍须完整读包并核验。"""
    _, paths = _pending()
    items = []
    for path in paths:
        stat = path.stat()
        items.append(
            (str(path), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        )
    return tuple(items)


def inventory() -> dict:
    directory = inbox()
    files = [p.name for p in list_packages(directory)]
    _, feed = _feed(directory)
    result = {"directory": str(directory), "file_count": len(files), "files": files}
    if feed is not None:
        result["feed"] = feed
    return result


def stage_package(data: bytes) -> dict:
    """网页只写本机收件目录，不能通过 API 选择读写路径。"""
    return receive_package(inbox(), data)


def _scan(paths: list[Path], cutoff: str, local: Path) -> tuple[dict[str, dict], dict[str, dict]]:
    """同月多份以整月标准行摘要判断，日期和传输文件名不决定发布优先级。"""
    months, origins = {}, {}
    size = 0
    for path in paths:
        data = read_package(path)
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
        if month not in months:
            months[month] = snap
            origins[month] = {
                "source": "本机目录" if path.parent == local else "外部目录",
                "package_sha256": sha256(data).hexdigest(),
            }
    return months, origins


def _apply(
    conn, months: dict[str, dict], origins: dict[str, dict], task_id: int, actor: str
) -> tuple[list[str], int]:
    # 与在线更新共享验证对照、边界重复、历史修订、车型唯一性、顺序及正式发布逻辑。
    published = dict(snapshots.list_published_snapshots(conn))
    added = []
    rows = 0
    for month, snap in sorted(months.items()):
        if month in published:
            if published[month].get("sha256") != snap["sha256"]:
                raise ValueError(f"{month} 与已入库销量冲突，不允许覆盖")
            check_source(published[month], month)
            continue
        expected = publication.next_month(conn)
        if month != expected:
            raise ValueError(f"缺少 {expected} 离线包，不能跳月发布 {month}")
        info = origins[month]
        provenance = f"离线包 · {info['source']} · {actor} · {info['package_sha256']}"
        idx = publication.add_snapshot(conn, snap, provenance, task_id=task_id)
        rows += publication.ingest_months(conn, snapshot_id=idx)
        record = snapshots.snapshot_record(conn, idx)
        if not record or record["state"] != "已入库":
            reason = record["note"] if record else "缺少当前快照"
            raise ValueError(f"{month} 未通过发布校验，{reason}")
        added.append(month)
    return added, rows


def publish_pending(task_id: int, actor: str, *, cutoff: str | None = None) -> tuple[str, str]:
    """由持有更新锁的任务调用。截止月不含当月，整批成功后才替换可见视图。"""
    try:
        directory, paths = _pending()
        if paths and not market.is_using_teacher():
            raise ValueError("当前基准数据与核验原件不一致")
        months, origins = _scan(paths, cutoff or datetime.now(CST).strftime("%Y-%m"), directory)
        added, rows = [], 0
        with db_conn() as conn:
            if paths:
                conn.execute("BEGIN IMMEDIATE")
                added, rows = _apply(conn, months, origins, task_id, actor)
            stored = snapshots.published_months(conn)
    except ValueError as exc:
        return "异常隔离", f"离线批次未入库，{exc}"[:400]
    except OSError as exc:
        return "失败", f"无法读取本机离线包，请检查目录及权限。{exc}"[:400]

    # 提交后若刷新中断，外部设备可能已拔出，需对照全库已发布月份而非仅看仍在场的包。
    published = dict(market.EXTENDED.published_snapshots)
    refresh = (
        added
        or stored != published.keys()
        or any(published.get(m) != s["sha256"] for m, s in months.items())
    )
    if refresh:
        try:
            publication.reload_view()
        except Exception as exc:
            return "失败", f"数据已入库，版本刷新失败。请重跑离线任务或重启服务。{exc}"[:400]
    if not paths:
        if refresh:
            return "无变化", "暂无新包，已从已入库快照恢复最新发布版本。"
        return "无变化", "暂无已送达的离线销量包，保留现有数据。"
    if not added:
        message = "已恢复最新发布版本。" if refresh else "未重复入库。"
        return "无变化", f"{len(paths)} 个离线包的销量均已存在，{message}"
    return "已入库", f"离线入库 {len(added)} 个月共 {rows} 条，已刷新最新发布版本至 {added[-1]}。"
