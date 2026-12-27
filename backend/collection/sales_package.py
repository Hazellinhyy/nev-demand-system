"""无网络依赖的整月销量交换格式。摘要只能检查完整性，文件须由可信来源提供。"""

import hashlib
import json
import logging
import math
import os
import stat
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from uuid import uuid4

from ..verification.audit import BUNDLE, verify_snapshot

PACKAGE_FORMAT = "nev-sales-v1"
PACKAGE_SUFFIX = ".nev-sales.json"
MAX_PACKAGE_BYTES = 8 * 1024 * 1024
_STAGE_LOCK = Lock()
_WEB_PREFIX = ".nev-upload-"


class DeliveryPending(OSError):
    """审核已提交，文件仍待转入收件目录。"""


def _json(value) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


def _validate(snapshot, expected_month):
    if not isinstance(snapshot, dict) or not isinstance(expected_month, str):
        raise ValueError("缺少月度销量快照")
    _check_depth(snapshot)
    result = verify_snapshot(snapshot, expected_month)
    if result["status"] != "verified":
        raise ValueError("无法作为离线更新包：" + result["message"])
    if expected_month < "2026-06":
        raise ValueError("基准月份不能作为新增销量导入")
    if result["evidence"] == "row_hashes":
        # 旧快照没有可重算的原始网页文本。仅兼容随仓库分发、可独立对照的原件。
        original = BUNDLE / (expected_month + ".json")
        if not original.is_file() or _json(read_snapshot(original)) != _json(snapshot):
            raise ValueError("旧快照必须与原件一致，否则请用新版采集器重新抓取逐页可见文本")


def pack_snapshot(snap: dict) -> bytes:
    """打包原始快照，保留页内凭据和请求时间，不将 CSV 当成来源。"""
    _validate(snap, snap.get("month") if isinstance(snap, dict) else None)
    payload = _json(
        {
            "format": PACKAGE_FORMAT,
            "month": snap["month"],
            "snapshot_sha256": hashlib.sha256(_json(snap)).hexdigest(),
            "snapshot": snap,
        }
    )
    if len(payload) > MAX_PACKAGE_BYTES:
        raise ValueError("离线包超过 8 MiB")
    return payload


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("销量 JSON 中存在重复字段，无法确认原始记录")
    return result


def _finite_number(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("销量 JSON 中存在非有限数值")
    return number


def _check_depth(container: dict | list, depth: int = 1) -> None:
    # 正常月包从根对象到分页单元格只有几层。跨平台统一上限，避免依赖解释器的递归阈值。
    if depth > 32:
        raise ValueError("销量 JSON 嵌套过深")
    children = container.values() if isinstance(container, dict) else container
    for child in children:
        if isinstance(child, (dict, list)):
            _check_depth(child, depth + 1)


def _decode_json(data: bytes) -> dict:
    """原始快照、离线包及旧版对照原件统一解析，禁止后一个同名字段覆盖前一个。"""
    try:
        document = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_unique_keys,
            parse_float=_finite_number,
            parse_constant=_finite_number,
        )
    except (json.JSONDecodeError, UnicodeError, RecursionError) as exc:
        raise ValueError("无法解析销量 JSON，请检查 UTF-8 编码、文件完整性和嵌套深度") from exc
    if not isinstance(document, dict):
        raise ValueError("需要销量快照或离线包 JSON 对象")
    return document


def read_snapshot(path: Path) -> dict:
    """以快照本身为深度起点，打包时增加的外层元数据不占用快照的嵌套限额。"""
    document = _decode_json(path.read_bytes())
    _check_depth(document)
    return document


def unpack_snapshot(data: bytes) -> dict:
    """在信任任何月份、文件名或行内容前检查整包，再按页复算。"""
    if not data or len(data) > MAX_PACKAGE_BYTES:
        raise ValueError("离线包为空或超过 8 MiB")
    try:
        package = _decode_json(data)
        if (
            set(package) != {"format", "month", "snapshot_sha256", "snapshot"}
            or package["format"] != PACKAGE_FORMAT
        ):
            raise ValueError("需要 nev-sales-v1 离线包，不能直接使用普通快照或 CSV")
        snap = package["snapshot"]
        if package["snapshot_sha256"] != hashlib.sha256(_json(snap)).hexdigest():
            raise ValueError("离线包快照 SHA256 校验不通过")
        _validate(snap, package["month"])
        return snap
    except (UnicodeError, RecursionError) as exc:
        raise ValueError("无法解析离线包，请检查 UTF-8 JSON 是否完整") from exc


def _identity(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def read_package(path: Path) -> bytes:
    """不读取链接和设备文件。校验读取前后的文件身份，避免接收正在复制的包。"""
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("仅支持普通文件")
    with path.open("rb") as source:
        opened = os.fstat(source.fileno())
        if _identity(before) != _identity(path.lstat()) or (
            opened.st_ino and before.st_ino and not os.path.samestat(before, opened)
        ):
            raise OSError("读取前文件已被更换")
        data = source.read(MAX_PACKAGE_BYTES + 1)
        after = os.fstat(source.fileno())
    if _identity(before) != _identity(path.lstat()) or _identity(opened) != _identity(after):
        raise OSError("检测到月包正在写入，请在复制完成后重试")
    return data


def list_packages(directory: Path, *, external: bool = False) -> list[Path]:
    # 同进程的本机收件和扫描共用短锁。外部介质只读，等待设备时不能阻塞本机。
    with nullcontext() if external else _STAGE_LOCK:
        return sorted(
            path
            for path in directory.iterdir()
            if path.name.endswith(PACKAGE_SUFFIX) and not path.is_symlink() and path.is_file()
        )


def receive_package(directory: Path, data: bytes) -> dict:
    """投递端与管理员上传使用相同协议。先完整校验，在目标目录写入临时文件后原子改名。"""
    with pending_delivery(directory, data) as (result, _):
        return result


def _package_name(month: str, data: bytes) -> str:
    return f"{month}-{hashlib.sha256(data).hexdigest()}{PACKAGE_SUFFIX}"


def _receipt(name: str, temp: Path) -> str:
    # 每次上传绑定独立凭据。同名历史审计不能授权本次未提交的暂存件。
    return f"{name} · 暂存凭据 {temp.name}"


def _publish(temp: Path, target: Path, before: os.stat_result) -> None:
    if _identity(temp.lstat()) != _identity(before):
        raise OSError("暂存文件发生变化")
    if target.is_symlink() or target.exists():
        raise FileExistsError("保留收件目录内已有的同名文件")
    temp.replace(target)


@contextmanager
def pending_delivery(directory: Path, data: bytes, *, commit: Callable[[], None] | None = None):
    """网页上传先提交含暂存凭据的审计，再公开文件。独立投递工具不依赖数据库。"""
    snap = unpack_snapshot(data)
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("请先接入可信的月包目录，不支持符号链接")
    name = _package_name(snap["month"], data)
    target = directory / name
    with _STAGE_LOCK:
        created = not target.exists() and not target.is_symlink()
        result = {
            "name": name,
            "month": snap["month"],
            "sha256": snap["sha256"],
            "row_count": len(snap["rows"]),
            "created": created,
        }
        if not created:
            if read_package(target) != data:
                raise ValueError("同名离线包内容不一致，已保留原文件")
            yield result, name
            if commit is not None:
                commit()
        else:
            prefix = f"{_WEB_PREFIX}{uuid4().hex}-" if commit is not None else None
            file = NamedTemporaryFile(dir=directory, prefix=prefix, suffix=".part", delete=False)
            temp = Path(file.name)
            committed = False
            try:
                with file:
                    file.write(data)
                    file.flush()
                    os.fsync(file.fileno())
                staged = temp.stat()
                yield result, _receipt(name, temp)
                if commit is not None:
                    commit()
                    committed = True
                try:
                    _publish(temp, target, staged)
                except OSError as exc:
                    if committed:
                        raise DeliveryPending("已暂存，等待恢复") from exc
                    raise
            finally:
                if not committed:
                    temp.unlink(missing_ok=True)


def recover_uploads(directory: Path, approved: Callable[[str, str], bool]) -> None:
    """仅恢复本机已登记的完整暂存件。无凭据、损坏和冲突的文件留在原位。"""
    with _STAGE_LOCK:
        for temp in directory.glob(f"{_WEB_PREFIX}*.part"):
            try:
                before = temp.lstat()
                data = read_package(temp)
                month = unpack_snapshot(data)["month"]
                name = _package_name(month, data)
                if approved(month, _receipt(name, temp)):
                    _publish(temp, directory / name, before)
            except (OSError, ValueError):
                logging.warning("暂存月包异常或存在同名文件，已跳过恢复")
