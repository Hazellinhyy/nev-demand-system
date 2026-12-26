"""文件归档的完整性与写入补偿。只访问上传目录内的单个普通文件。"""

from __future__ import annotations

import logging
import secrets
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from ..core.config import MAX_UPLOAD_BYTES, get_upload_dir


class ArchiveError(ValueError):
    """可向已授权的档案访问者展示，不带本机路径。"""


def _target(name: str) -> Path:
    if not name or name in (".", "..") or any(x in name for x in ("/", "\\", ":", "\0")):
        raise ArchiveError("归档路径无效，请检查登记信息。")
    path = get_upload_dir() / name
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ArchiveError("归档文件类型异常，请核对原件。")
    return path


def verified_bytes(row) -> bytes:
    """摘要与后续解析使用同一份字节，文件缺失或被替换时不生成质量分数。"""
    try:
        with _target(row["stored_name"]).open("rb") as stream:
            blob = stream.read(MAX_UPLOAD_BYTES + 1)
    except OSError as exc:
        raise ArchiveError("归档文件缺失或不可读，请恢复原件。") from exc
    if not row["sha256"]:
        raise ArchiveError("归档缺少登记摘要，请核对原件后重新上传。")
    if (
        not blob
        or len(blob) > MAX_UPLOAD_BYTES
        or len(blob) != row["size_bytes"]
        or sha256(blob).hexdigest() != row["sha256"]
    ):
        raise ArchiveError("归档内容和登记摘要不符，请恢复原件。")
    return blob


@contextmanager
def new_file(content: bytes, suffix: str):
    """外层退出晚于 SQLite 提交，写入、审计或提交失败时仅清理本次新建的文件。"""
    if suffix not in {".csv", ".xlsx"}:
        raise ArchiveError("仅支持 CSV 和 XLSX 文件。")
    root = get_upload_dir()
    root.mkdir(parents=True, exist_ok=True)
    path = root / (secrets.token_hex(16) + suffix)
    stream = path.open("xb")
    try:
        with stream:
            stream.write(content)
        yield path.name
    except BaseException:
        path.unlink(missing_ok=True)
        raise


@dataclass
class Removal:
    cleanup_pending: bool = False
    shared: bool = False


def _shared_attachment(target: Path, other_names: list[str]) -> bool:
    def normalized(name: str) -> str:
        return unicodedata.normalize("NFC", name.casefold())

    # 大小写和 Unicode 归一化只用于筛选。最终以所在卷实际解析的文件为准。
    key = normalized(target.name)
    for name in other_names:
        if name == target.name:
            return True
        if normalized(name) == key:
            other = _target(name)
            if other.exists() and target.samefile(other):
                return True
    return False


@contextmanager
def staged_delete(name: str, other_names: list[str]):
    """先在同目录内改名，事务回滚还原原件，提交后才清除内容。"""
    target = _target(name)
    state = Removal()
    if not target.exists():
        yield state
        return
    if _shared_attachment(target, other_names):
        state.shared = True
        yield state
        return
    pending = target.with_name(f".{target.name}.{secrets.token_hex(8)}.pending-delete")
    target.rename(pending)
    try:
        yield state
    except BaseException:
        pending.rename(target)
        raise
    try:
        pending.unlink()
    except OSError:
        state.cleanup_pending = True
        logging.getLogger(__name__).warning("归档已注销，仍需清理待删除文件 %s", pending.name)
