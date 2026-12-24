from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Dict, List, Optional

from ..core.database import db_conn
from ..schemas.experiments import CompareModelsResponse


def ensure_experiment_columns(conn: sqlite3.Connection) -> None:
    """幂等确保 forecast_runs 包含 status、data_version、spec_revision、config_json 列。"""
    cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(forecast_runs)").fetchall()}
    if "status" not in cols:
        conn.execute("ALTER TABLE forecast_runs ADD COLUMN status TEXT NOT NULL DEFAULT 'private'")
    if "data_version" not in cols:
        conn.execute("ALTER TABLE forecast_runs ADD COLUMN data_version TEXT")
    if "spec_revision" not in cols:
        conn.execute("ALTER TABLE forecast_runs ADD COLUMN spec_revision TEXT")
    if "config_json" not in cols:
        conn.execute("ALTER TABLE forecast_runs ADD COLUMN config_json TEXT")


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
    ensure_experiment_columns(conn)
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
    return int(cur.lastrowid)


def snapshot_digest(snapshot: dict) -> str:
    raw = json.dumps(
        snapshot, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def _read_run(row: sqlite3.Row, compact: bool = False) -> dict:
    item = dict(row)
    try:
        result, config, metrics = (
            json.loads(item[key] or "{}") for key in ("result_json", "config_json", "metrics_json")
        )
        if not all(isinstance(obj, dict) for obj in (result, config, metrics)):
            raise ValueError
        embedded = result.get("config") or {}
        if config.get("snapshot_schema") or (
            isinstance(embedded, dict) and embedded.get("snapshot_schema")
        ):
            source = result.get("comparison" if config.get("kind") == "compare" else "research")
            if (
                not isinstance(source, dict)
                or snapshot_digest(source) != config.get("snapshot_digest")
                or embedded != config
                or result.get("metrics") != metrics
            ):
                raise ValueError
    except ValueError:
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
        and (kind == "compare" or result["research"].get("inputs", {}).get("schema") == 1),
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
            "(json_extract(f.config_json,'$.version_key')=? OR "
            "coalesce(f.data_version,json_extract(f.result_json,'$.version'))=?)"
        )
        args.extend([version, version])
    if kind:
        clauses.append("coalesce(json_extract(f.config_json,'$.kind'),'compare')=?")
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
        ensure_experiment_columns(active)
        total = active.execute("SELECT count(*)" + sql, args).fetchone()[0]
        rows = active.execute(
            "SELECT f.*,u.username" + sql + " ORDER BY f.id DESC LIMIT ? OFFSET ?",
            [*args, limit, (page - 1) * limit],
        )
        return {
            "items": [_read_run(r, compact=compact) for r in rows],
            "total": total,
            "page": page,
            "page_size": limit,
        }
    finally:
        if conn is None:
            active.close()


def query_experiment_runs_for_user(
    user: Dict[str, object], conn: Optional[sqlite3.Connection] = None
) -> List[Dict[str, object]]:
    return search_experiment_runs(user, conn=conn)["items"]


def get_experiment_run_by_id(run_id: int, conn: sqlite3.Connection) -> Optional[Dict[str, object]]:
    ensure_experiment_columns(conn)
    row = conn.execute(
        "SELECT * FROM forecast_runs WHERE id=?",
        (run_id,),
    ).fetchone()
    return _read_run(row, compact=True) if row else None


def update_experiment_run_status(run_id: int, status: str, conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE forecast_runs SET status=? WHERE id=?", (status, run_id))
