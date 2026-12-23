from __future__ import annotations

import json
import sqlite3
from typing import Dict, List, Optional

from ..core.database import db_conn


def ensure_experiment_columns(conn: sqlite3.Connection) -> None:
    """幂等确保 forecast_runs 包含 status、data_version、spec_revision、config_json 列。"""
    cols = {
        str(r[1])
        for r in conn.execute("PRAGMA table_info(forecast_runs)").fetchall()
    }
    if "status" not in cols:
        conn.execute(
            "ALTER TABLE forecast_runs ADD COLUMN status TEXT NOT NULL DEFAULT 'private'"
        )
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


def query_experiment_runs_for_user(
    user: Dict[str, object], conn: Optional[sqlite3.Connection] = None
) -> List[Dict[str, object]]:
    own_conn = conn is None
    active_conn = db_conn() if own_conn else conn  # type: ignore[assignment]
    try:
        ensure_experiment_columns(active_conn)
        select_cols = (
            "f.id,f.user_id,u.username,f.vehicle,f.energy_type,f.horizon,f.algorithm,"
            "f.metrics_json,f.result_json,f.status,f.data_version,f.spec_revision,f.config_json,f.created_at"
        )
        if user["role"] == "admin":
            rows = active_conn.execute(
                f"SELECT {select_cols} FROM forecast_runs f JOIN users u ON u.id=f.user_id ORDER BY f.id DESC LIMIT 200"
            ).fetchall()
        elif user["role"] == "analyst":
            rows = active_conn.execute(
                f"SELECT {select_cols} FROM forecast_runs f JOIN users u ON u.id=f.user_id WHERE f.user_id=? ORDER BY f.id DESC LIMIT 100",
                (user["id"],),
            ).fetchall()
        else:
            rows = active_conn.execute(
                f"SELECT {select_cols} FROM forecast_runs f JOIN users u ON u.id=f.user_id WHERE f.status='published' ORDER BY f.id DESC LIMIT 100",
                (),
            ).fetchall()

        items: List[Dict[str, object]] = []
        for r in rows:
            row_dict = dict(r)
            result_obj = json.loads(row_dict["result_json"] or "{}")
            config_obj = (
                json.loads(row_dict["config_json"])
                if row_dict.get("config_json")
                else {
                    "vehicle": row_dict.get("vehicle"),
                    "energy_type": row_dict.get("energy_type"),
                    "horizon": row_dict.get("horizon"),
                    "algorithm": row_dict.get("algorithm"),
                    "mode": result_obj.get("mode"),
                }
            )
            items.append(
                {
                    **row_dict,
                    "data_version": row_dict.get("data_version")
                    or result_obj.get("version"),
                    "spec_revision": row_dict.get("spec_revision")
                    or result_obj.get("spec_revision"),
                    "config": config_obj,
                    "metrics": json.loads(row_dict["metrics_json"] or "{}"),
                    "result": result_obj,
                }
            )
        return items
    finally:
        if own_conn:
            active_conn.close()


def get_experiment_run_by_id(
    run_id: int, conn: sqlite3.Connection
) -> Optional[Dict[str, object]]:
    ensure_experiment_columns(conn)
    row = conn.execute(
        "SELECT id,vehicle,algorithm,status,data_version,spec_revision FROM forecast_runs WHERE id=?",
        (run_id,),
    ).fetchone()
    return dict(row) if row else None


def update_experiment_run_status(
    run_id: int, status: str, conn: sqlite3.Connection
) -> None:
    conn.execute(
        "UPDATE forecast_runs SET status=? WHERE id=?", (status, run_id)
    )
