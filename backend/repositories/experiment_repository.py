from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from typing import Dict, Optional

from ..core.database import db_conn, inserted_id
from ..schemas.experiments import CompareModelsResponse


def insert_experiment_run(
    user_id: int,
    vehicle: str,
    energy_type: Optional[str],
    horizon: int,
    algorithm: str,
    metrics_dict: Dict[str, object],
    result_payload: Dict[str, object],
    data_version: str,
    spec_revision: str,
    config_dict: Dict[str, object],
    created_at: str,
    conn: sqlite3.Connection,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO forecast_runs(
            user_id, vehicle, energy_type, horizon, algorithm,
            metrics_json, result_json, data_version, spec_revision, config_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            vehicle,
            energy_type,
            int(horizon),
            algorithm,
            json.dumps(metrics_dict, ensure_ascii=False),
            json.dumps(result_payload, ensure_ascii=False),
            data_version,
            spec_revision,
            json.dumps(config_dict, ensure_ascii=False),
            created_at,
        ),
    )
    return inserted_id(cur)


def snapshot_digest(snapshot: dict) -> str:
    raw = json.dumps(
        snapshot, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def _finite_number(text: str) -> float:
    # Python 的 JSON 解析器默认接受 NaN、Infinity，合法指数也可能溢出为无穷。
    value = float(text)
    if not math.isfinite(value):
        raise ValueError
    return value


def load_archive(item: dict) -> tuple[dict, dict, dict]:
    """在线读取和备份采用同一快照类型映射，旧版无独立摘要的记录只解析。"""
    result, config, metrics = (
        json.loads(item.get(key) or "{}", parse_constant=_finite_number, parse_float=_finite_number)
        for key in ("result_json", "config_json", "metrics_json")
    )
    if not all(isinstance(obj, dict) for obj in (result, config, metrics)):
        raise ValueError
    # 无独立摘要的旧记录可以缺列，但已有字段必须能安全生成列表和报告。
    if not isinstance(config.get("kind", "compare"), str):
        raise ValueError
    for name in ("single", "comparison", "research"):
        if result.get(name) is not None and not isinstance(result[name], dict):
            raise ValueError
    single = result.get("single") or {}
    for key in ("history_labels", "history_values", "forecast_labels", "forecast_values"):
        if key in single and not isinstance(single[key], list):
            raise ValueError
    if not isinstance((result.get("research") or {}).get("inputs", {}), dict):
        raise ValueError
    embedded = result.get("config")
    if config.get("snapshot_schema") or (
        isinstance(embedded, dict) and embedded.get("snapshot_schema")
    ):
        key = {
            "compare": "comparison",
            "single": "single",
            "rolling": "research",
            "battery": "research",
        }.get(config.get("kind"))
        source = result.get(key)
        # 部分早期配置没有冗余索引字段，只核对快照中实际记录的项目。
        columns = (
            "vehicle",
            "energy_type",
            "algorithm",
            "horizon",
            "data_version",
            "spec_revision",
        )
        if (
            not isinstance(source, dict)
            or snapshot_digest(source) != config.get("snapshot_digest")
            or embedded != config
            or result.get("metrics") != metrics
            or any(item[k] != config[k] for k in columns if k in item and k in config)
        ):
            raise ValueError
    return result, config, metrics


def _read_run(row: sqlite3.Row, compact: bool = False) -> dict:
    item = dict(row)
    try:
        result, config, metrics = load_archive(item)
    except (TypeError, ValueError, RecursionError):
        # 保留编号和发布状态以便管理员撤回，列表不返回受损快照或错误指标。
        item.update(integrity_error=True)
        result, config, metrics, compact = {}, {}, {}, True
    config = config or {
        key: item.get(key) for key in ("vehicle", "energy_type", "horizon", "algorithm")
    }
    if "mode" not in config and result.get("mode"):
        config["mode"] = result["mode"]
    comp = result.get("comparison") or {}
    kind = config.get("kind", "compare")
    # 老版实验可含有完整的原始对比表，但部分只存了最优模型摘要。
    if kind == "compare" and comp:
        try:
            parsed = CompareModelsResponse.model_validate(comp)
            complete = (
                bool(parsed.results)
                and 0 < parsed.test_months < len(parsed.history_labels)
                and len(parsed.history_labels) == len(parsed.history_values)
                and (
                    not parsed.best_by_rmse
                    or any(r.algorithm == parsed.best_by_rmse for r in parsed.results)
                )
            )
        except ValueError:
            complete = False
    elif kind == "single":
        data = result.get("single") or {}
        complete = (
            bool(data.get("history_labels"))
            and len(data["history_labels"]) == len(data.get("history_values", []))
            and len(data.get("forecast_labels", []))
            == len(data.get("forecast_values", []))
            == item["horizon"]
        )
    else:
        complete = kind in ("rolling", "battery") and bool(result.get("research"))
    item.update(
        data_version=item["data_version"] or result.get("version"),
        spec_revision=item["spec_revision"] or result.get("spec_revision"),
        config=config,
        metrics=metrics,
        result=result,
        kind=kind,
        title=config.get("title") or item["vehicle"],
        parent_id=config.get("parent_id"),
        summary_only=not complete,
        can_rerun=complete
        and config.get("snapshot_schema") == 1
        and (
            kind in ("compare", "single") or result["research"].get("inputs", {}).get("schema") == 1
        ),
    )
    if compact:
        for key in ("result", "result_json", "metrics_json", "config_json"):
            item.pop(key)
    return item


def search_experiment_runs(
    user: dict,
    *,
    conn: Optional[sqlite3.Connection] = None,
    run_id: Optional[int] = None,
    page: int = 1,
    page_size: Optional[int] = None,
    vehicle: str = "",
    energy_type: str = "",
    algorithm: str = "",
    username: str = "",
    version: str = "",
    kind: str = "",
    date_from=None,
    date_to=None,
    compact: bool = False,
) -> dict:
    """先在数据库内限制可见范围，再计数、分页。详情与导出复用同一授权条件。"""
    clauses, args = [], []
    if user["role"] == "analyst":
        clauses.append("f.user_id=?")
        args.append(user["id"])
    elif user["role"] != "admin":
        clauses.append("f.status='published'")
    # 详情页的来源链接也要满足访问者当前的授权范围，不能从子报告继承可见性。
    visibility = " AND ".join(clauses) or "1=1"
    viewer_args = args.copy()
    if run_id is not None:
        clauses.append("f.id=?")
        args.append(run_id)
    for column, needle in (("f.vehicle", vehicle), ("u.username", username)):
        if needle:
            clauses.append(f"instr(lower({column}),lower(?))>0")
            args.append(needle.strip())
    for column, value in (
        ("coalesce(f.energy_type,'全部能源类型')", energy_type),
        ("f.algorithm", algorithm),
    ):
        if value:
            clauses.append(f"{column}=?")
            args.append(value)
    if version:
        clauses.append(
            "((CASE WHEN json_valid(f.config_json) THEN json_extract(f.config_json,'$.version_key') END)=? OR "
            "coalesce(f.data_version,CASE WHEN json_valid(f.result_json) THEN json_extract(f.result_json,'$.version') END)=?)"
        )
        args.extend([version, version])
    if kind:
        clauses.append(
            "CASE WHEN json_valid(f.config_json) THEN coalesce(json_extract(f.config_json,'$.kind'),'compare') "
            "WHEN coalesce(f.config_json,'')='' THEN 'compare' END=?"
        )
        args.append(kind)
    for operator, day in ((">=", date_from), ("<=", date_to)):
        if day:
            clauses.append(f"date(f.created_at, '+8 hours') {operator} ?")
            args.append(str(day))
    sql = " FROM forecast_runs f JOIN users u ON u.id=f.user_id"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    limit = page_size or (200 if user["role"] == "admin" else 100)
    active = conn if conn is not None else db_conn()
    try:
        # 同一次读取中，计数和列表必须看到相同的发布状态。复用连接时由调用方管理事务。
        if conn is None:
            active.execute("BEGIN")
        total = active.execute("SELECT count(*)" + sql, args).fetchone()[0]
        # 在授权和筛选之后修正越界页。其他用户撤回报告后，原来的末页可能已不存在。
        page = max(1, min(page, (total + limit - 1) // limit))
        rows = active.execute(
            "SELECT f.*,u.username" + sql + " ORDER BY f.id DESC LIMIT ? OFFSET ?",
            [*args, limit, (page - 1) * limit],
        )
        items = [_read_run(row, compact=compact) for row in rows]
        if run_id is not None and items:
            parent = items[0]["parent_id"]
            if type(parent) is int and 0 < parent < 2**63:
                items[0]["can_open_parent"] = (
                    active.execute(
                        "SELECT 1 FROM forecast_runs f WHERE f.id=? AND " + visibility,
                        [parent, *viewer_args],
                    ).fetchone()
                    is not None
                )
    finally:
        if conn is None:
            active.close()
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": limit,
    }


def get_experiment_run_by_id(run_id: int, conn: sqlite3.Connection) -> Optional[Dict[str, object]]:
    row = conn.execute(
        "SELECT * FROM forecast_runs WHERE id=?",
        (run_id,),
    ).fetchone()
    return _read_run(row, compact=True) if row else None


def update_experiment_run_status(run_id: int, status: str, conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE forecast_runs SET status=? WHERE id=?", (status, run_id))
