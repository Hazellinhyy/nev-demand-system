"""文件摘要。备份与验证始终重读，展示和实验按文件元数据缓存。"""

import hashlib
from functools import lru_cache
from pathlib import Path


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@lru_cache(maxsize=8)
def _digest_at(path: Path, size: int, modified_ns: int, changed_ns: int) -> str:
    return file_sha256(path)


def cached_sha256(path: Path) -> str:
    stat = path.stat()
    return _digest_at(path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
