from __future__ import annotations

import hmac
import json
import secrets
from datetime import datetime, timezone
from typing import Optional

import numpy as np
import pandas as pd
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError

from ..core.database import db_conn
from ..domain import forecasting
from ..domain.forecasting import ALGORITHM_NAMES
from ..domain.forecasting.algorithms import (
    SARIMA_INITIALIZATION,
    SARIMA_SEASONAL_START,
    checked_forecast,
    effective_model,
)
from ..domain.forecasting.registry import compare_parameters
from ..domain.forecasting.validation import last_observation
from ..domain.research import battery_analysis, rolling_analysis
from ..repositories.experiment_repository import (
    get_experiment_run_by_id,
    insert_experiment_run,
    search_experiment_runs,
    snapshot_digest,
    update_experiment_run_status,
)
from ..repositories.user_repository import record_audit_log
from ..schemas.experiments import CompareModelsResponse
from ..schemas.forecast import ForecastResponse, SingleReportRequest
from ..verification.audit import BASEHASH
from .algorithm_catalog import library_versions
from .auth_service import check_write_access
from .forecast_service import capture_history, estimate, get_forecast, model_note
from .market_service import current_snapshot, month_text
from .peer_forecast import explanation as peer_explanation

# 仅复制冻结时已有的来源字段，历史实验缺少的摘要不能从当前市场补写。
_SOURCE_FIELDS = (
    "source_digest",
    "base_file_digest",
    "specs_file_digest",
    "version_digest",
    "spec_digest",
    "published_snapshots",
)


# 仅用于核实浏览器回传的对比结果。已归档实验的读取与重跑不依赖进程密钥。
_COMPARE_KEY = secrets.token_bytes(32)


def _json_bytes(obj) -> bytes:
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode()


def _token(user_id: int, comparison: dict) -> str:
    return hmac.new(_COMPARE_KEY, _json_bytes([user_id, comparison]), "sha256").hexdigest()


def _comparison_fields(value: dict) -> dict:
    # 先归一化 API 中的可空字段与数字，兼容浏览器将 1.0 回传为 1。
    return CompareModelsResponse.model_validate(value).model_dump(
        mode="json", exclude={"snapshot_token"}, exclude_none=False
    )


def _capture_inputs(
    vehicle: str, horizon: int, energy_type: Optional[str], version_digest: str | None = None
) -> dict:
    snapshot = current_snapshot()
    if version_digest is not None and version_digest != snapshot.version_digest:
        raise HTTPException(409, "市场版本已变化，请刷新车型数据后重新比较或导出。")
    rows, series, scope, observations = capture_history(vehicle, energy_type, snapshot)
    size = len(series)
    test_size = min(12, max(3, size // 5))
    history = month_text(pd.Series(series.index))
    future = pd.date_range(
        last_observation(series) + pd.offsets.MonthBegin(1), periods=horizon, freq="MS"
    )
    inputs = {
        **snapshot.metadata(),
        "added_months": [month for month in history if month in snapshot.added_months],
        "energy_type": energy_type,
        "vehicle": str(rows.iloc[0].vehicle),
        "horizon": horizon,
        "test_months": test_size,
        "train_months": size - test_size,
        "history_months": size,
        "history_labels": history,
        "history_values": [int(x) for x in series],
        "observations": observations,
        **scope,
        "extrapolation_enabled": not scope["stale"],
        "forecast_labels": [] if scope["stale"] else month_text(pd.Series(future)),
    }
    # 提示含当前日历月，样本摘要只对业务输入负责。
    stable = {k: v for k, v in inputs.items() if k != "date_note"}
    inputs["input_digest"] = snapshot_digest(stable)
    return inputs


def _failure_reason(exc: Exception) -> str:
    """只向页面输出可理解的失败原因，不回传依赖库堆栈、路径或内部对象。"""
    text = str(exc).strip()
    if "xgboost" in text.lower():
        return "未安装可选依赖 XGBoost，该算法不可用"
    if isinstance(exc, ValueError) and 0 < len(text) <= 60 and not set("/\\") & set(text):
        return text
    return f"模型拟合失败（{type(exc).__name__}），未参与评选"


def _evaluate(inputs: dict, names=None) -> dict:
    """仅用冻结输入和切分，不查当前市场版本。"""
    values = np.asarray(inputs["history_values"], dtype=float)
    test_size = inputs["test_months"]
    if len(values) - test_size < 18:
        raise HTTPException(
            400, inputs["date_note"] + "历史数据不足，至少需要22个连续月份记录才能进行统一算法对比"
        )
    train, actual = values[:-test_size], values[-test_size:]
    results = []
    for name in ALGORITHM_NAMES if names is None else names:
        try:
            issues = []
            pred = checked_forecast(
                forecasting._predict_named(train, test_size, name, issues), test_size
            )
            metrics = forecasting._metrics(actual, pred)
            future = (
                []
                if inputs["stale"]
                else checked_forecast(
                    forecasting._predict_named(values, inputs["horizon"], name, issues),
                    inputs["horizon"],
                )
            )
            note = None
            if name == "SARIMA" and len(train) < SARIMA_SEASONAL_START and not issues:
                note = SARIMA_INITIALIZATION
            elif effective_model(train, name) != name:
                note = f"留出验证使用{effective_model(train, name)}。"
            if not inputs["stale"] and effective_model(values, name) != name:
                note = (note or "") + f"最终拟合使用{effective_model(values, name)}。"
            results.append(
                {
                    "algorithm": name,
                    **metrics,
                    "forecast": [int(round(x)) for x in future],
                    "forecast_raw": [float(x) for x in future],
                    "validation_forecast": [int(round(x)) for x in pred],
                    "validation_forecast_raw": [float(x) for x in pred],
                    "status": "拟合未收敛，仅展示" if issues else "成功",
                    "reason": note,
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
                    "forecast_raw": [],
                    "validation_forecast_raw": [],
                    "status": "计算失败，未参与评选",
                    "reason": _failure_reason(exc),
                }
            )
    valid = [x for x in results if x["mae"] is not None and x["status"] == "成功"]
    best = min(valid, key=lambda x: x["rmse"]) if valid else None
    return {
        **inputs,
        "executed_at": datetime.now(timezone.utc).isoformat(),
        "results": results,
        "best_by_rmse": best["algorithm"] if best else None,
        "protocol": inputs["date_note"]
        + "按时间顺序留出最近月份作为测试集。所有算法采用相同切分。该测试期参与选模，不能据此判断入选模型未来表现。"
        "用未取整预测计算误差，MAE、RMSE 越低越好。MAPE 排除实际销量为零的月份。"
        "sMAPE 使用两倍绝对误差除以真实值与预测值的绝对值之和，分母加 1e-9。"
        "未收敛的模型仅展示，不参与本次测试区间的 RMSE 选优。",
    }


def run_compare_models(
    vehicle: str,
    horizon: int = 6,
    energy_type: Optional[str] = None,
    *,
    user: Optional[dict] = None,
    version_digest: str | None = None,
) -> dict:
    result = _evaluate(_capture_inputs(vehicle, horizon, energy_type, version_digest))
    if isinstance(user, dict):
        result["snapshot_token"] = _token(user["id"], _comparison_fields(result))
    return result


def _store(user: dict, config: dict, metrics: dict, payload: dict) -> int:
    config = jsonable_encoder({**config, "executed_by": user["username"]})
    snapshot = payload.get("comparison") or payload.get("research") or payload.get("single")
    if snapshot:
        config["snapshot_digest"] = snapshot_digest(snapshot)
    result = {
        **payload,
        "config": config,
        "version": config["data_version"],
        "spec_revision": config["spec_revision"],
        "metrics": metrics,
        **{k: config[k] for k in ("vehicle", "energy_type", "algorithm", "horizon")},
    }
    with db_conn() as conn:
        # 训练或重跑可能耗时较长。写锁内核实权限，防止撤权后保存或复制其他人的实验。
        conn.execute("BEGIN IMMEDIATE")
        check_write_access(conn, user, roles=("admin", "analyst"))
        rid = insert_experiment_run(
            user_id=user["id"],
            vehicle=config["vehicle"],
            energy_type=config["energy_type"],
            horizon=config["horizon"],
            algorithm=config["algorithm"],
            metrics_dict=metrics,
            result_payload=result,
            data_version=config["data_version"],
            spec_revision=config["spec_revision"],
            config_dict=config,
            created_at=datetime.now(timezone.utc).isoformat(),
            conn=conn,
        )
        record_audit_log(
            actor_id=user["id"],
            actor_username=user["username"],
            action="experiment.rerun" if config.get("parent_id") else "experiment.save",
            target_type="forecast_run",
            target_id=str(rid),
            result="saved",
            detail=f"保存实验 #{rid} {config['title']}，数据版本 {config['data_version']}，"
            f"原实验 {config.get('parent_id') or '无'}",
            conn=conn,
        )
    return rid


def create_single_report(user: dict, request: SingleReportRequest) -> dict:
    if current_snapshot().version_digest != request.expected_digest:
        raise HTTPException(409, "市场数据已更新，请刷新历史销量再生成报告")
    data = get_forecast(**request.model_dump(exclude={"expected_digest"}))
    if data["version_digest"] != request.expected_digest:
        raise HTTPException(409, "市场数据已更新，请刷新历史销量再生成报告")
    return _store_single(user, data)


def _store_single(user: dict, forecast: dict, parent_id: int | None = None) -> dict:
    data = ForecastResponse.model_validate(forecast).model_dump(mode="json")
    actual = data["history_values"]
    labels = data["history_labels"]
    predicted = data["forecast_values"]
    horizon = len(predicted)
    recent = sum(actual[-3:]) / 3
    average = sum(predicted) / horizon
    basis = (
        "经核验的月度车系销量基准数据"
        if data.get("base_file_digest") == BASEHASH
        else "本机载入的月度车系销量数据"
    )
    added = sorted(set(labels).intersection(data.get("published_snapshots") or {}))
    if added:
        basis += "及鸥维数据乘用车月销量榜增量"
    data.update(
        created_at=datetime.now(timezone.utc).isoformat(),
        source_note=f"{basis}。用车系榜单销量近似衡量需求，不代表全国总量。",
        conclusion=f"末三个月月均实绩 {recent:,.0f} 辆。数据截止后 {horizon} 个月预计合计 {sum(predicted):,} 辆，月均 {average:,.0f} 辆。预测值仅供情景参考。",
    )
    inputs = {"labels": labels, "sales": actual, "observations": data["observations"]}
    preset = compare_parameters().get(data["algorithm"])
    if data.get("peer_inputs"):
        inputs["peer_inputs"] = data["peer_inputs"]
        preset = data["peer_inputs"]["parameters"]
        data["selection_note"] = peer_explanation(data["peer_inputs"])
    else:
        data["selection_note"] = model_note(
            data["algorithm"], data["model"], len(actual), data["metrics"]
        )
    config = {
        "snapshot_schema": 1,
        "kind": "single",
        "parent_id": parent_id,
        "title": f"{data['vehicle']} · {horizon} 个月需求预测",
        "algorithm": data["model"],
        "horizon": horizon,
        "history_months": len(actual),
        "train_start": labels[0],
        "train_end": labels[-1],
        "data_version": data["version"],
        "executed_at": data["created_at"],
        **{
            k: data[k]
            for k in (
                "vehicle",
                "energy_type",
                "mode",
                "as_of",
                "stale",
                "last_observation",
                "date_note",
                "spec_revision",
                "version_key",
                *_SOURCE_FIELDS,
            )
            if k in data
        },
        "added_months": added,
        "parameters": {
            "algorithm": data["algorithm"] or "auto",
            "horizon": horizon,
            "preset": preset,
        },
        "input_digest": snapshot_digest(inputs),
        "libraries": library_versions(),
    }
    rid = _store(user, config, data["metrics"] or {}, {"single": data})
    return {"id": rid, "saved": True}


def _store_comparison(user: dict, comp: dict, parent_id: Optional[int] = None) -> int:
    labels = comp["history_labels"]
    size = comp["test_months"]
    algorithm = comp["best_by_rmse"] or ""
    metrics = next((r for r in comp["results"] if r["algorithm"] == algorithm), {})
    scope = {k: comp[k] for k in ("mode", "as_of", "stale", "date_note", "last_observation")}
    config = {
        "snapshot_schema": 1,
        "kind": "compare",
        "title": f"{comp['vehicle']} 销量对比",
        "parent_id": parent_id,
        "algorithm": algorithm,
        **scope,
        **{
            k: comp[k]
            for k in (
                "vehicle",
                "energy_type",
                "horizon",
                "history_months",
                "test_months",
                "train_months",
                "version_key",
                "spec_revision",
                "added_months",
                "executed_at",
            )
        },
        "first_observation": labels[0],
        "train_start": labels[0],
        "train_end": labels[-size - 1],
        "test_start": labels[-size],
        "test_end": labels[-1],
        "data_version": comp["version"],
        **{k: comp[k] for k in _SOURCE_FIELDS if k in comp},
        "input_digest": comp["input_digest"],
        "parameters": {
            k: v
            for k, v in compare_parameters().items()
            if k in {r["algorithm"] for r in comp["results"]}
        },
        "libraries": library_versions(),
    }
    return _store(user, config, metrics, {"comparison": comp, **scope})


def save_experiment_run(payload: dict, user: dict) -> dict:
    comp = payload.get("comparison", {})
    if not isinstance(comp, dict):
        raise HTTPException(409, "对比数据无效，请重新运行")
    model = payload.get("vehicle", comp.get("vehicle"))
    energy = payload.get("energy_type", comp.get("energy_type"))
    steps = payload.get("horizon", comp.get("horizon", 6))
    if not isinstance(model, str) or (energy is not None and not isinstance(energy, str)):
        raise HTTPException(400, "车型或能源筛选不正确")
    if type(steps) is not int or not 1 <= steps <= 12:
        raise HTTPException(400, "外推期数应为1至12")
    metrics = payload.get("metrics", {})
    if not isinstance(metrics, dict):
        raise HTTPException(400, "模型指标格式错误")
    try:
        inputs = _capture_inputs(model, steps, energy)
    except HTTPException as exc:
        if comp and exc.status_code in {404, 409}:
            raise HTTPException(409, "当前数据已变化，请核对筛选条件并重新对比") from exc
        raise
    if inputs["stale"] and (not comp or metrics.get("forecast")):
        raise HTTPException(409, inputs["date_note"])
    if comp:
        try:
            verified = _comparison_fields(comp)
            expected = _token(user["id"], verified)
        except (ValidationError, ValueError) as exc:
            raise HTTPException(409, "对比结果不完整，请重新运行") from exc
        token = comp.get("snapshot_token")
        if (
            not isinstance(token, str)
            or not token.isascii()
            or not hmac.compare_digest(token, expected)
            or verified["input_digest"] != inputs["input_digest"]
        ):
            raise HTTPException(409, "对比结果、数据、筛选或版本已变化，请重新对比")
        rid = _store_comparison(user, verified)
    else:
        # 兼容旧客户端的纯摘要提交。绝不将其标记为后端执行过的完整实验。
        try:
            _json_bytes(metrics)
        except ValueError as exc:
            raise HTTPException(400, "指标不能包含无效数字") from exc
        config = {
            "kind": "compare",
            "title": f"{model} 销量对比（仅摘要）",
            "data_version": inputs["version"],
            "algorithm": str(payload.get("algorithm", "")),
            **{
                k: inputs[k]
                for k in (
                    "vehicle",
                    "energy_type",
                    "horizon",
                    "mode",
                    "version_key",
                    "spec_revision",
                    *_SOURCE_FIELDS,
                    "input_digest",
                    "as_of",
                )
            },
        }
        rid = _store(user, config, metrics, {"mode": inputs["mode"]})
    return {"id": rid, "saved": True}


def evaluate_research(
    user: dict, kind: str, inputs: dict, *, save: bool, parent_id: int | None = None
) -> tuple[dict, int | None]:
    """新实验和重跑均从冻结输入计算，不读取当前档案或市场版本。"""
    analysis = rolling_analysis if kind == "rolling" else battery_analysis
    try:
        result = analysis(inputs)
    except (ValueError, ArithmeticError) as ex:
        raise HTTPException(422, "研究输入校验失败，请检查所选月份、研究样本与参数范围。") from ex
    result = dict(
        result,
        version=inputs["version"],
        version_key=inputs["version_key"],
        spec_revision=inputs["spec_revision"],
        **{k: inputs[k] for k in _SOURCE_FIELDS if k in inputs},
    )
    rid = None
    if save:
        title = result["vehicle"] + " · " + result["algorithm"]
        rid = save_research_snapshot(user, kind, title, {**result, "inputs": inputs}, parent_id)
    return result, rid


def save_research_snapshot(
    user: dict, kind: str, title: str, result: dict, parent_id: int | None = None
) -> int:
    """仅供服务端研究流程调用。研究明细原样保存，不套用单车销量切分。"""
    if kind not in {"rolling", "battery"} or not isinstance(result, dict) or not result:
        raise ValueError("研究实验类型或结果无效")
    research = jsonable_encoder(result)
    inputs = research.get("inputs") or research
    digest = snapshot_digest(inputs)
    config = {
        "snapshot_schema": 1,
        "kind": kind,
        "title": title,
        "parent_id": parent_id,
        "vehicle": str(research.get("vehicle") or title),
        "energy_type": research.get("energy_type"),
        "algorithm": str(research.get("algorithm") or ""),
        "horizon": int(research.get("horizon") or 0),
        "data_version": str(research.get("version") or "未知"),
        "version_key": research.get("version_key") or research.get("version"),
        "spec_revision": str(research.get("spec_revision") or ""),
        "executed_at": research.get("executed_at") or datetime.now(timezone.utc).isoformat(),
        **{k: research[k] for k in _SOURCE_FIELDS if k in research},
        "input_digest": digest,
        "libraries": library_versions(),
        **{
            key: research.get(key)
            for key in ("parameters", "as_of", "train_start", "train_end", "test_start", "test_end")
        },
    }
    return _store(user, config, research.get("metrics") or {}, {"research": research})


# 报告正文与业务结果。新增加的输入、复现参数等字段需经确认后才可对普通用户返回。
_REPORT_FIELDS = frozenset(
    """
    kind title parent_id vehicle maker energy_type algorithm horizon version version_key data_version
    as_of mode stale date_note series_note last_observation executed_at executed_by created_at
    train_start train_end test_start test_end history_months train_months test_months months
    history_labels history_values observations forecast_labels forecast_values metrics protocol
    model selected_model conclusion source_note selection_note note
    results models best_by_rmse best_model extrapolation_enabled
    details scores series later reference events checks vehicles
    """.split()
)


def report_for_user(item: dict, user: dict) -> dict:
    """只过滤 HTTP 响应。保留兼容字段，避免序列化副本绕过正文的可见范围。"""
    if user["role"] in {"admin", "analyst"}:
        return item

    def business_fields(section: dict) -> dict:
        fields = {key: value for key, value in section.items() if key in _REPORT_FIELDS}
        if isinstance(fields.get("vehicles"), list):
            fields["vehicles"] = [
                {
                    key: row[key]
                    for key in ("vehicle", "month", "sales", "low", "high", "configs")
                    if key in row
                }
                for row in fields["vehicles"]
                if isinstance(row, dict)
            ]
        return fields

    public = {**item, "config": business_fields(item["config"]), "can_rerun": False}
    public.pop("spec_revision", None)
    if "result" in item:
        result = item["result"]
        public["result"] = {**business_fields(result), "config": public["config"]}
        for name in ("single", "comparison", "research"):
            if isinstance(result.get(name), dict):
                public["result"][name] = business_fields(result[name])
        for key in ("config", "metrics", "result"):
            public[key + "_json"] = json.dumps(public[key], ensure_ascii=False)
    return public


def list_experiment_runs(user: dict, **filters) -> dict:
    if (
        filters.get("date_from")
        and filters.get("date_to")
        and filters["date_from"] > filters["date_to"]
    ):
        raise HTTPException(400, "开始日期不能晚于结束日期")
    page = search_experiment_runs(user, **filters)
    page["items"] = [report_for_user(item, user) for item in page["items"]]
    return page


def experiment_detail(run_id: int, user: dict) -> dict:
    items = search_experiment_runs(user, run_id=run_id)["items"]
    if not items:
        raise HTTPException(404, "实验记录不存在或无权查看")
    if items[0].get("integrity_error"):
        raise HTTPException(409, "实验快照校验失败，请联系管理员检查归档")
    return items[0]


def verified_single(run_id: int, user: dict) -> dict:
    """只从有权读取且通过完整性检查的单车档案取数。"""
    run = experiment_detail(run_id, user)
    if run["kind"] != "single" or not run["can_rerun"]:
        raise HTTPException(409, "仅支持有完整输入和摘要的单车预测报告。")
    return run["result"]["single"]


def rerun_experiment(run_id: int, user: dict) -> dict:
    run = experiment_detail(run_id, user)
    if not run["can_rerun"]:
        raise HTTPException(409, "旧实验缺少已核实的完整输入，无法按原样本重跑")
    if run["kind"] == "single":
        original = run["result"]["single"]
        forecast, model, metrics, algorithm = estimate(
            np.asarray(original["history_values"], dtype=float),
            run["horizon"],
            original["algorithm"],
            peer_inputs=original.get("peer_inputs"),
        )
        return _store_single(
            user,
            {
                **original,
                "forecast_values": forecast,
                "model": model,
                "selected_model": model,
                "algorithm": algorithm,
                "metrics": metrics,
            },
            run_id,
        )
    source = run["result"]["comparison" if run["kind"] == "compare" else "research"]
    if run["kind"] == "compare":
        # 不读当前市场数据，也不沿用父记录的输出、执行人或选优结论。
        inputs = {
            k: v
            for k, v in source.items()
            if k
            not in {
                "executed_at",
                "results",
                "best_by_rmse",
                "protocol",
                "best_model",
                "models",
                "snapshot_token",
            }
        }
        # 旧报告保留当时实际比较的候选集合和顺序，新增模型只用于新实验。
        names = [row["algorithm"] for row in source["results"]]
        rid = _store_comparison(user, _evaluate(inputs, names), run_id)
    else:
        inputs = source.get("inputs")
        if not inputs or inputs.get("schema") != 1:
            raise HTTPException(409, "原始研究输入不完整，无法重跑")
        _, rid = evaluate_research(user, run["kind"], inputs, save=True, parent_id=run_id)
    return {"id": rid, "saved": True}


def set_experiment_run_publish_state(run_id: int, payload: dict, user: dict) -> dict:
    published = payload.get("published", True)
    if not isinstance(published, bool):
        raise HTTPException(400, "请选择发布或撤回报告")
    status = "published" if published else "private"
    with db_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        actor = check_write_access(conn, user)
        row = get_experiment_run_by_id(run_id, conn)
        if not row:
            raise HTTPException(404, "实验记录不存在")
        if published and row.get("integrity_error"):
            raise HTTPException(409, "实验快照校验失败，不可发布")
        update_experiment_run_status(run_id, status, conn)
        record_audit_log(
            actor_id=actor["id"],
            actor_username=actor["username"],
            action="experiment.publish" if published else "experiment.unpublish",
            target_type="forecast_run",
            target_id=str(run_id),
            result=status,
            detail=f"设置实验 #{run_id} ({row['vehicle']} / {row['algorithm']}) 状态为 {status}",
            conn=conn,
        )
    return {"id": run_id, "status": status}
