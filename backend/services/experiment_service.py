from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from typing import Optional

import pandas as pd
from fastapi import HTTPException

from ..core.database import db_conn
from ..domain.forecasting import (
    ALGORITHM_NAMES,
    _metrics as _domain_metrics,
    _predict_named as _domain_predict_named,
)
from ..repositories.user_repository import record_audit_log
from .forecast_service import (
    _series_for_vehicle,
    observation_log,
    time_scope,
)
from .market_service import data_label, month_text


def _resolve_predict_named():
    """支持测试中对 backend.main._predict_named 的 monkeypatch。"""
    main_mod = sys.modules.get("backend.main")
    if main_mod is not None and hasattr(main_mod, "_predict_named"):
        return getattr(main_mod, "_predict_named")
    return _domain_predict_named


def _resolve_metrics():
    main_mod = sys.modules.get("backend.main")
    if main_mod is not None and hasattr(main_mod, "_metrics"):
        return getattr(main_mod, "_metrics")
    return _domain_metrics


def run_compare_models(
    vehicle: str,
    horizon: int = 6,
    energy_type: Optional[str] = None,
) -> dict:
    series = _series_for_vehicle(vehicle, energy_type)
    scope = time_scope(series)
    values = series.to_numpy(dtype=float)
    test_size = min(12, max(3, len(values) // 5))
    if len(values) - test_size < 18:
        raise HTTPException(
            400,
            scope["date_note"]
            + "历史数据不足，至少需要22个连续月份记录才能进行统一算法对比",
        )
    train, actual = values[:-test_size], values[-test_size:]
    predict_fn = _resolve_predict_named()
    metrics_fn = _resolve_metrics()
    results = []
    for name in ALGORITHM_NAMES:
        try:
            issues = []
            pred = predict_fn(train, test_size, name, issues)
            m = metrics_fn(actual, pred)
            future = (
                []
                if scope["stale"]
                else predict_fn(values, horizon, name, issues)
            )
            results.append(
                {
                    "algorithm": name,
                    **m,
                    "forecast": [int(round(x)) for x in future],
                    "validation_forecast": [int(round(x)) for x in pred],
                    "status": "拟合未收敛，仅展示" if issues else "成功",
                }
            )
        except Exception as exc:
            results.append(
                {
                    "algorithm": name,
                    "mae": None,
                    "rmse": None,
                    "mape": None,
                    "smape": None,
                    "forecast": [],
                    "validation_forecast": [],
                    "status": f"不可用：{str(exc)[:90]}",
                }
            )
    valid = [x for x in results if x["mae"] is not None and x["status"] == "成功"]
    best = min(valid, key=lambda x: x["rmse"]) if valid else None
    labels = month_text(
        pd.Series(
            pd.date_range(
                series.index.max() + pd.offsets.MonthBegin(1),
                periods=horizon,
                freq="MS",
            )
        )
    )
    return {
        "version": data_label(),
        "energy_type": energy_type,
        "vehicle": vehicle,
        "horizon": horizon,
        "test_months": test_size,
        "history_months": len(values),
        "history_labels": month_text(pd.Series(series.index)),
        "history_values": [int(x) for x in values],
        "observations": observation_log(vehicle, energy_type, series),
        **scope,
        "forecast_labels": [] if scope["stale"] else labels,
        "results": results,
        "best_by_rmse": best["algorithm"] if best else None,
        "protocol": scope["date_note"]
        + "按时间顺序留出最近月份作为测试集；所有算法使用相同训练/测试切分；MAE、RMSE越低越好，MAPE仅对真实值非零月份计算，另报告sMAPE。明确报告未收敛的模型仅展示，不参与选择。",
    }


def save_experiment_run(payload: dict, user: dict) -> dict:
    if (
        not isinstance(payload.get("comparison", {}), dict)
        or payload.get("comparison", {}).get("version", data_label()) != data_label()
    ):
        raise HTTPException(409, "数据版本已变化，请重新对比")
    if not isinstance(payload.get("metrics", {}), dict):
        raise HTTPException(400, "模型指标格式错误")
    comp = payload.get("comparison", {})
    model = payload.get("vehicle", "")
    energy = payload.get("energy_type")
    steps = payload.get("horizon", 6)
    if not isinstance(steps, int) or not 1 <= steps <= 12:
        raise HTTPException(400, "外推期数应为1至12")
    series = _series_for_vehicle(model, energy)
    scope = time_scope(series)
    expected = (
        []
        if scope["stale"]
        else [
            (series.index.max() + pd.offsets.MonthBegin(i + 1)).strftime("%Y-%m")
            for i in range(steps)
        ]
    )
    if comp and (
        comp.get("vehicle") != model
        or comp.get("energy_type") != energy
        or comp.get("forecast_labels") != expected
        or comp.get("history_labels") != month_text(pd.Series(series.index))
        or comp.get("mode") != scope["mode"]
    ):
        raise HTTPException(409, "车型、筛选或月份已变更，请重新对比")
    if scope["stale"] and (
        not comp
        or payload.get("metrics", {}).get("forecast")
        or any(
            x.get("forecast")
            for x in comp.get("results", [])
            if isinstance(x, dict)
        )
    ):
        raise HTTPException(409, scope["date_note"])
    payload.update(scope)
    payload["version"] = data_label()
    with db_conn() as conn:
        cur = conn.execute(
            "INSERT INTO forecast_runs(user_id,vehicle,energy_type,horizon,algorithm,metrics_json,result_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                user["id"],
                payload.get("vehicle", ""),
                payload.get("energy_type"),
                int(payload.get("horizon", 6)),
                payload.get("algorithm", ""),
                json.dumps(payload.get("metrics", {}), ensure_ascii=False),
                json.dumps(payload, ensure_ascii=False),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        rid = cur.lastrowid
        record_audit_log(
            actor_id=user["id"],
            actor_username=user["username"],
            action="experiment.save",
            target_type="forecast_run",
            target_id=str(rid),
            result="saved",
            detail=f"保存实验 #{rid}（车型={model}，算法={payload.get('algorithm', '')}）",
            conn=conn,
        )
    return {"id": rid, "saved": True}


def list_experiment_runs(user: dict) -> dict:
    with db_conn() as conn:
        if user["role"] == "admin":
            rows = conn.execute(
                "SELECT f.id,f.user_id,u.username,f.vehicle,f.energy_type,f.horizon,f.algorithm,f.metrics_json,f.result_json,f.status,f.created_at FROM forecast_runs f JOIN users u ON u.id=f.user_id ORDER BY f.id DESC LIMIT 200"
            ).fetchall()
        elif user["role"] == "analyst":
            rows = conn.execute(
                "SELECT f.id,f.user_id,u.username,f.vehicle,f.energy_type,f.horizon,f.algorithm,f.metrics_json,f.result_json,f.status,f.created_at FROM forecast_runs f JOIN users u ON u.id=f.user_id WHERE f.user_id=? ORDER BY f.id DESC LIMIT 100",
                (user["id"],),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT f.id,f.user_id,u.username,f.vehicle,f.energy_type,f.horizon,f.algorithm,f.metrics_json,f.result_json,f.status,f.created_at FROM forecast_runs f JOIN users u ON u.id=f.user_id WHERE f.status='published' ORDER BY f.id DESC LIMIT 100",
                (),
            ).fetchall()
    return {
        "items": [
            {
                **dict(r),
                "metrics": json.loads(r["metrics_json"] or "{}"),
                "result": json.loads(r["result_json"] or "{}"),
            }
            for r in rows
        ]
    }


def set_experiment_run_publish_state(
    run_id: int, payload: dict, user: Optional[dict] = None
) -> dict:
    published = bool(payload.get("published", True))
    status = "published" if published else "private"
    with db_conn() as conn:
        row = conn.execute(
            "SELECT id,vehicle,algorithm FROM forecast_runs WHERE id=?", (run_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "实验记录不存在")
        conn.execute(
            "UPDATE forecast_runs SET status=? WHERE id=?", (status, run_id)
        )
        record_audit_log(
            actor_id=user["id"] if user else None,
            actor_username=user["username"] if user else "admin",
            action="experiment.publish" if published else "experiment.unpublish",
            target_type="forecast_run",
            target_id=str(run_id),
            result=status,
            detail=f"设置实验 #{run_id} ({row['vehicle']} / {row['algorithm']}) 状态为 {status}",
            conn=conn,
        )
    return {"id": run_id, "status": status}
