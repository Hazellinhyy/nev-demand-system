"""按归档版本呈现可复算的检验结果，不混入运行库后续发布的月份。"""

import hashlib

from fastapi import HTTPException

from ..core.config import ROOT

STUDY = ROOT / "docs" / "验收样例" / "推荐规则外部检验.json"
STUDY_SHA256 = "7c1e005f50c5956525abdbb9694f6b38102e6878be14e9ff25b450b9bfdb5a8a"


def read_study() -> bytes:
    try:
        data = STUDY.read_bytes()
    except OSError as exc:
        raise HTTPException(503, "缺少多车检验档案，请恢复完整项目文件。") from exc
    if hashlib.sha256(data).hexdigest() != STUDY_SHA256:
        raise HTTPException(409, "多车检验档案与归档摘要不符，停止展示。")
    return data
