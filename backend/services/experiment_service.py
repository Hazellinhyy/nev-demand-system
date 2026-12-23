from __future__ import annotations

import sys
from datetime import datetime, timezone
from typing import Optional

import pandas as pd
from fastapi import HTTPException

from ..audit import BASEHASH
from ..core.database import db_conn
from ..domain.forecasting import (
    ALGORITHM_NAMES,
    _metrics as _domain_metrics,
    _predict_named as _domain_predict_named,
)
from ..repositories.experiment_repository import (
    get_experiment_run_by_id,
    insert_experiment_run,
    query_experiment_runs_for_user,
    update_experiment_run_status,
)
from ..repositories.user_repository import record_audit_log
from .forecast_service import (
    _series_for_vehicle,
    observation_log,
    time_scope,
)
from .market_service import SPEC_REV, data_label, month_text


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


def _resolve_spec_rev() -> str:
    main_mod = sys.modules.get("backend.main")
    if main_mod is not None and hasattr(main_mod, "SPEC_REV"):
        return str(getattr(main_mod, "SPEC_REV") or "")
    return str(SPEC_REV or "")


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
        "spec_revision": _resolve_spec_rev(),
        "source_digest": BASEHASH[:12],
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

    current_version = data_label()
    current_spec_rev = _resolve_spec_rev()
    test_size = min(12, max(3, len(series) // 5))
    run_config = {
        "vehicle": model,
        "energy_type": energy,
        "horizon": int(steps),
        "algorithm": payload.get("algorithm", ""),
        "mode": scope["mode"],
        "first_observation": series.index.min().strftime("%Y-%m"),
        "last_observation": scope.get("last_observation"),
        "as_of": scope.get("as_of"),
        "history_months": len(series),
        "test_months": test_size,
        "data_version": current_version,
        "spec_revision": current_spec_rev,
    }
    payload.update(scope)
    payload["version"] = current_version
    payload["spec_revision"] = current_spec_rev
    payload["config"] = run_config
    created_at = datetime.now(timezone.utc).isoformat()

    with db_conn() as conn:
        rid = insert_experiment_run(
            user_id=user["id"],
            vehicle=model,
            energy_type=energy,
            horizon=int(steps),
            algorithm=str(payload.get("algorithm", "")),
            metrics_dict=payload.get("metrics", {}),
            result_payload=payload,
            data_version=current_version,
            spec_revision=current_spec_rev,
            config_dict=run_config,
            created_at=created_at,
            conn=conn,
        )
        record_audit_log(
            actor_id=user["id"],
            actor_username=user["username"],
            action="experiment.save",
            target_type="forecast_run",
            target_id=str(rid),
            result="saved",
            detail=f"保存实验 #{rid}（车型={model}，算法={payload.get('algorithm', '')}，版本={current_version}，参数版本={current_spec_rev}）",
            conn=conn,
        )
    return {"id": rid, "saved": True}


def list_experiment_runs(user: dict) -> dict:
    return {"items": query_experiment_runs_for_user(user)}


def set_experiment_run_publish_state(
    run_id: int, payload: dict, user: Optional[dict] = None
) -> dict:
    published = bool(payload.get("published", True))
    status = "published" if published else "private"
    with db_conn() as conn:
        row = get_experiment_run_by_id(run_id, conn)
        if not row:
            raise HTTPException(404, "实验记录不存在")
        update_experiment_run_status(run_id, status, conn)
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
