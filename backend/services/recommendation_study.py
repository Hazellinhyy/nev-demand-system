"""按归档版本呈现可复算的检验结果，不混入运行库后续发布的月份。"""

import hashlib
from pathlib import Path

from fastapi import HTTPException

from ..core.config import ROOT

STUDY = ROOT / "docs" / "验收样例" / "推荐规则外部检验.json"
STUDY_SHA256 = "7c1e005f50c5956525abdbb9694f6b38102e6878be14e9ff25b450b9bfdb5a8a"


ROLLING_STUDY = ROOT / "docs" / "验收样例" / "九期滚动检验.json"
ROLLING_SHA256 = "fe184d80e429ea0451829d44d9aebb68a3aeb53bdb213a32cf9eb30c6c83917d"


PEER_STUDY = ROOT / "docs" / "验收样例" / "车群季节修正复核.json"
PEER_SHA256 = "9ec2732003964f05a15ff7e8e2630a2d21fb10d434abc6a1f8599249e90f1d08"


def read_peer_study() -> bytes:
    return _read(PEER_STUDY, PEER_SHA256)


def read_study() -> bytes:
    return _read(STUDY, STUDY_SHA256)


def read_rolling_study() -> bytes:
    return _read(ROLLING_STUDY, ROLLING_SHA256)


def _read(path: Path, expected: str) -> bytes:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise HTTPException(503, "缺少多车检验档案，请恢复完整项目文件。") from exc
    if hashlib.sha256(data).hexdigest() != expected:
        raise HTTPException(409, "多车检验档案与归档摘要不符，停止展示。")
    return data
