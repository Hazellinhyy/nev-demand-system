"""无网络依赖的整月销量交换格式。摘要只能检查完整性，文件须由可信来源提供。"""

import hashlib
import json
from datetime import datetime

from ..verification.audit import BUNDLE, load_json, verify_snapshot
from .oweidata import CST

PACKAGE_FORMAT = "nev-sales-v1"
PACKAGE_SUFFIX = ".nev-sales.json"
MAX_PACKAGE_BYTES = 8 * 1024 * 1024


def _json(value) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


def _validate(snapshot, expected_month):
    if not isinstance(snapshot, dict) or not isinstance(expected_month, str):
        raise ValueError("缺少月度销量快照")
    result = verify_snapshot(snapshot, expected_month)
    if result["status"] != "verified":
        raise ValueError("无法作为离线更新包：" + result["message"])
    if expected_month < "2026-06":
        raise ValueError("基准月份不能作为新增销量导入")
    try:
        started = datetime.fromisoformat(snapshot["started"])
        finished = datetime.fromisoformat(snapshot["finished"])
        if not started.tzinfo or not finished.tzinfo or finished < started:
            raise ValueError
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError("需要有时区且顺序正确的采集起止时间") from exc
    if expected_month >= min(
        started.astimezone(CST).strftime("%Y-%m"), datetime.now(CST).strftime("%Y-%m")
    ):
        raise ValueError("只接受采集时已结束的月份")
    if result["evidence"] == "row_hashes":
        # 旧快照没有可重算的原始网页文本。仅兼容随仓库分发、可独立对照的原件。
        original = BUNDLE / (expected_month + ".json")
        if not original.is_file() or load_json(original)["sha256"] != result["sha256"]:
            raise ValueError("非随包月份需要逐页可见文本证据，请用新版采集器重新抓取")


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
        raise ValueError("离线包中存在重复字段")
    return result


def unpack_snapshot(data: bytes) -> dict:
    """在信任任何月份、文件名或行内容前检查整包，再按页复算。"""
    if not data or len(data) > MAX_PACKAGE_BYTES:
        raise ValueError("离线包为空或超过 8 MiB")
    try:
        package = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_keys)
        if (
            not isinstance(package, dict)
            or set(package) != {"format", "month", "snapshot_sha256", "snapshot"}
            or package["format"] != PACKAGE_FORMAT
        ):
            raise ValueError("需要 nev-sales-v1 离线包，不能直接使用普通快照或 CSV")
        snap = package["snapshot"]
        if package["snapshot_sha256"] != hashlib.sha256(_json(snap)).hexdigest():
            raise ValueError("离线包快照 SHA256 校验不通过")
        _validate(snap, package["month"])
        return snap
    except (json.JSONDecodeError, UnicodeError, RecursionError) as exc:
        raise ValueError("无法解析离线包，请检查 UTF-8 JSON 是否完整") from exc
