"""以同一版本的末段连续月销量做扩窗验证，复用现有单车算法与误差定义。"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd
from fastapi import HTTPException

from ..core.singleflight import singleflight
from ..domain import forecasting
from ..domain.forecasting import peer
from ..domain.forecasting.algorithms import (
    SARIMA_INITIALIZATION,
    SARIMA_SEASONAL_START,
    ForecastRangeError,
    checked_forecast,
    effective_model,
)
from ..domain.forecasting.registry import LEGACY_NAMES, PRESETS, WEIGHTED
from .forecast_service import capture_history
from .market_service import current_snapshot
from .peer_forecast import calibration

HORIZONS = (1, 3, 6, 12)
_MIN_TRAIN = 8  # 与单车预测的历史样本下限一致。
_MAX_FOLDS = 3
_SEASONAL = {"季节性朴素", "Holt-Winters", "SARIMA"}
_PROTOCOL = (
    "仅使用最近连续月份。各周期均以预测期为步长，向前取最近 2 至 3 个互不重叠的测试窗口，"
    "从相同的起点逐折扩充训练集，首折至少 8 个月。同周期内所有算法使用相同切分。"
    "以未取整的预测减实际计算逐月误差，合并全部测试月计算指标。MAE、RMSE 单位为辆，"
    "MAPE、sMAPE 单位为 %，MAPE 排除销量为零的月份。未收敛或未完成全部折的算法不参与评选。"
    "波动系数为总体标准差除以均值，季节性为相隔 12 个月的销量相关系数，至少需要 24 个月。"
    "整段历史指标仅供描述。选模规则仅参考首折训练数据，波动系数达到 50% 时优先降低 MAE，"
    "否则优先降低 RMSE。同分且相关系数达到 0.5 时优先季节模型，否则优先非季节模型。"
    "逐折比较最低误差模型和季节修正加权均值，仅在每折均更好且合并误差至少低 10% 时采用前者。"
    "阈值为经验规则。滚动误差用于辅助选模，不代表未来准确率。"
)


def _profile(values: np.ndarray) -> dict:
    mean = float(np.mean(values))
    cv = round(float(np.std(values)) * 100 / mean, 3) if mean > 0 else None
    seasonal = None
    if len(values) >= 24:
        past, current = values[:-12], values[12:]
        if np.ptp(past) and np.ptp(current):
            seasonal = round(float(np.corrcoef(past, current)[0, 1]), 4)
    return {"volatility_pct": cv, "seasonality": seasonal}


def _origins(size: int, horizon: int) -> list[int]:
    """返回每折首个测试月的位置。训练数据严格止于该位置之前。"""
    folds = min(_MAX_FOLDS, (size - _MIN_TRAIN) // horizon)
    if folds < 2:
        return []
    return [size - k * horizon for k in range(folds, 0, -1)]


@singleflight
@lru_cache(maxsize=384)
def _fit(
    version_digest: str, algorithm: str, train: tuple[float, ...], steps: int
) -> tuple[tuple[float, ...], bool]:
    """只缓存不可变的预测值，版本摘要和训练序列同时参与键，失败不写缓存。"""
    issues: list[str] = []
    predicted = checked_forecast(
        forecasting._predict_named(np.asarray(train), steps, algorithm, issues), steps
    )
    return tuple(map(float, predicted)), bool(issues)


def _failure(algorithm: str, exc: Exception) -> str:
    if isinstance(exc, ForecastRangeError):
        return str(exc)
    if algorithm == "XGBoost" and "xgboost" in str(exc).lower():
        return "XGBoost 依赖不可用，请检查可选依赖。"
    if isinstance(exc, ImportError):
        return "当前环境缺少算法依赖。"
    return f"模型拟合或指标计算失败（{type(exc).__name__}），未参与评选。"


def _evaluate(
    name: str,
    series: tuple[float, ...],
    labels: list[str],
    horizon: int,
    origins: list[int],
    max_steps: dict[int, int],
    digest: str,
) -> dict:
    minimum = max(_MIN_TRAIN, PRESETS[name][0])
    result = {
        "algorithm": name,
        "mae": None,
        "rmse": None,
        "mape": None,
        "smape": None,
        "points": [],
        "status": "样本不足",
        "reason": None,
    }
    if not origins or origins[0] < minimum:
        result["reason"] = (
            f"首折至少需要 {minimum} 个月训练数据，当前只有 {origins[0]} 个月。"
            if origins
            else f"至少需要 {_MIN_TRAIN + 2 * horizon} 个月连续销量才能完成两折回测。"
        )
        return result

    incomplete = []
    points = []
    for fold, start in enumerate(origins, 1):
        try:
            # 同一个训练截止月只拟合一次，短期取长预测的前缀，不读取任何测试月。
            predictions, issues = _fit(digest, name, series[:start], max_steps[start])
        except Exception as exc:
            result.update(status="计算失败", reason=f"第 {fold} 折" + _failure(name, exc))
            return result
        if issues:
            incomplete.append(str(fold))
        for offset, predicted in enumerate(predictions[:horizon]):
            i = start + offset
            points.append(
                {
                    "fold": fold,
                    "train_start": labels[0],
                    "train_end": labels[start - 1],
                    "month": labels[i],
                    "actual": int(series[i]),
                    "predicted": predicted,
                    "error": predicted - series[i],
                }
            )
    try:
        scores = forecasting._metrics(
            np.array([point["actual"] for point in points], dtype=float),
            np.array([point["predicted"] for point in points]),
        )
        if any(value is not None and not np.isfinite(value) for value in scores.values()):
            raise ValueError("误差指标不是有限数")
    except Exception as exc:
        result.update(status="计算失败", reason=_failure(name, exc))
        return result
    result.update(**scores, points=points, status="成功")
    if incomplete:
        result.update(status="未收敛", reason=f"第 {'、'.join(incomplete)} 折未收敛，仅供核对。")
    elif name == "SARIMA" and origins[0] < SARIMA_SEASONAL_START:
        result["reason"] = SARIMA_INITIALIZATION
    elif name == WEIGHTED and any(
        effective_model(np.asarray(series[:start]), name) != name for start in origins
    ):
        result["reason"] = "不足 15 个月或同期基数为零的训练折只用近期加权均值。"
    elif name == "季节性朴素" and origins[0] < 12:
        result["reason"] = "不足 12 个月的训练折按原算法使用历史均值。"
    return result


def stable_choice(
    results: list[dict], winner: dict | None, metric: str, folds: int
) -> tuple[str | None, str]:
    """对照同一折的误差，避免某个异常月份主导选择。阈值不使用外层实绩。"""
    if not winner:
        return None, ""
    anchor = next(
        (r for r in results if r["algorithm"] == WEIGHTED and r["status"] == "成功"), None
    )
    name = winner["algorithm"]
    if not anchor:
        return name, "修正加权均值不可用，按滚动误差选择。"
    if name == WEIGHTED:
        return name, "季节修正加权均值的滚动误差最低。"

    def losses(row):
        errors = np.array([v["error"] for v in row["points"]]).reshape(folds, -1)
        return np.mean(errors**2 if metric == "rmse" else np.abs(errors), axis=1)

    wins = int(np.sum(losses(winner) < losses(anchor)))
    reduction = 100 * (1 - winner[metric] / anchor[metric]) if anchor[metric] else 0
    reliable = wins == folds and anchor[metric] > 0 and winner[metric] <= 0.9 * anchor[metric]
    return (name if reliable else WEIGHTED), (
        f"与{WEIGHTED}相比，{name} 在 {wins}/{folds} 折误差更低，合并 {metric.upper()} 降低 {reduction:.1f}%。"
        + (
            "满足逐折胜出且降幅达到 10% 的条件。"
            if reliable
            else "未满足每折均胜出且合并降幅达到 10% 的条件，保留加权均值。"
        )
    )


def _period(
    horizon: int,
    origins: list[int],
    series: tuple[float, ...],
    labels: list[str],
    max_steps: dict[int, int],
    digest: str,
    *,
    legacy: bool = False,
) -> dict:
    # 先按首折训练样本确定比较准则，再计算所有候选的留出误差。
    profile = (
        _profile(np.asarray(series[: origins[0]]))
        if origins
        else {"volatility_pct": None, "seasonality": None}
    )
    metric = "mae" if (profile["volatility_pct"] or 0) >= 50 else "rmse"
    seasonal = (profile["seasonality"] or 0) >= 0.5
    results = [
        _evaluate(name, series, labels, horizon, origins, max_steps, digest)
        for name in (LEGACY_NAMES if legacy else forecasting.ALGORITHM_NAMES)
    ]
    winner = min(
        (r for r in results if r["status"] == "成功"),
        key=lambda r: (r[metric], (r["algorithm"] in _SEASONAL) != seasonal),
        default=None,
    )
    if not origins:
        reason = (
            f"{horizon} 个月周期至少需要 {_MIN_TRAIN + 2 * horizon} 个月连续销量才能完成两折回测。"
        )
    elif winner is None:
        reason = "没有成功完成全部回测折的算法，请核对各模型状态。"
    else:
        reason = (
            f"{horizon} 个月周期共 {len(origins)} 折，{winner['algorithm']} 的滚动 "
            f"{metric.upper()} 最低（{winner[metric]:,.3f} 辆）。"
        )
    recommended, explanation = (
        stable_choice(results, winner, metric, len(origins))
        if not legacy
        else (winner["algorithm"] if winner else None, "")
    )
    return {
        "recommended_algorithm": recommended,
        "recommendation_note": explanation,
        "horizon": horizon,
        "folds": len(origins),
        **profile,
        "metric": metric,
        "best_algorithm": winner["algorithm"] if winner else None,
        "reason": reason,
        "results": results,
    }


def select_period(
    series: tuple[float, ...], labels: list[str], horizon: int, digest: str, *, legacy: bool = False
) -> dict:
    """单一周期的选模，只传入截止当时可用的销量。供外层检验和批量审计共用。"""
    origins = _origins(len(series), horizon)
    return _period(
        horizon, origins, series, labels, dict.fromkeys(origins, horizon), digest, legacy=legacy
    )


def forecast_at_origin(
    series: tuple[float, ...], labels: list[str], horizon: int, digest: str, *, legacy: bool = False
) -> dict:
    """在不知道检验期实绩的条件下，先封存推荐规则和两条固定基线的预测。"""
    if horizon not in HORIZONS or len(labels) != len(series) or len(series) < _MIN_TRAIN:
        raise ValueError("周期或输入序列不符合回测要求")
    period = select_period(series, labels, horizon, digest, legacy=legacy)
    name = period["recommended_algorithm"]
    detail = {
        "train_start": labels[0],
        "train_end": labels[-1],
        "train_months": len(labels),
        "folds": period["folds"],
        "metric": period["metric"],
        "algorithm": name,
        "reason": period["reason"] + period["recommendation_note"],
        "predictions": {},
    }
    if name:
        for method, algorithm in [
            ("selected", name),
            ("seasonal", "季节性朴素"),
            ("average", "移动平均"),
        ]:
            try:
                values, issues = _fit(digest, algorithm, series, horizon)
            except Exception as exc:
                detail.update(reason=_failure(algorithm, exc), predictions={})
                break
            if issues:
                detail.update(
                    reason=f"{algorithm} 在检验起点未收敛，无法进行配对检验。", predictions={}
                )
                break
            detail["predictions"][method] = list(values)
    return detail


def paired_scores(predictions: dict[str, list[float]], actual: list[int]) -> dict:
    if not actual or set(predictions) != {"selected", "seasonal", "average"}:
        raise ValueError("缺少配对预测或实际销量")
    if any(len(p) != len(actual) for p in predictions.values()):
        raise ValueError("预测月数与实绩月数不相同")
    return {
        key: forecasting._metrics(np.asarray(actual, dtype=float), np.asarray(values, dtype=float))
        for key, values in predictions.items()
    }


def _holdout(series: tuple[float, ...], labels: list[str], horizon: int, digest: str) -> dict:
    """独立的外层时间检验。检验的是选模流程，不能据此更改该起点的决定。"""
    required = horizon + max(12, _MIN_TRAIN + 2 * horizon)
    if len(series) < required:
        return {
            "reason": f"至少需要 {required} 个月，才能留出最后 {horizon} 个月检验，并在此前完成两折选模和去年同期对照。"
        }
    origin = forecast_at_origin(series[:-horizon], labels[:-horizon], horizon, digest)
    if not origin["predictions"]:
        return {"reason": origin["reason"]}
    actual = list(map(int, series[-horizon:]))
    predictions = origin["predictions"]
    metrics = paired_scores(predictions, actual)
    # 老版固定时点实验的三个方法保持原样。实时检验补上九期表现较好的加权基线。
    try:
        baseline, issues = _fit(digest, WEIGHTED, series[:-horizon], horizon)
        if issues:
            origin["weighted_note"] = "加权对照未收敛，本次不展示该项。"
        else:
            metrics["weighted"] = forecasting._metrics(np.asarray(actual), np.asarray(baseline))
            predictions["weighted"] = list(baseline)
    except Exception as exc:
        origin["weighted_note"] = f"加权对照未完成（{type(exc).__name__}），本次不展示该项。"
    return {**origin, "actual": actual, "months": labels[-horizon:], "metrics": metrics}


def get_recommendation(vehicle: str, horizon: int = 6, energy_type: str | None = None) -> dict:
    if horizon not in HORIZONS:
        raise HTTPException(422, "预测周期请选择 1、3、6 或 12 个月。")
    snapshot = current_snapshot()
    vehicle = vehicle.strip()
    rows, history, scope, observations = capture_history(vehicle, energy_type, snapshot)
    series = tuple(map(float, history))
    labels = pd.DatetimeIndex(history.index).strftime("%Y-%m").tolist()
    origins = {h: _origins(len(series), h) for h in HORIZONS}
    # 升序覆盖相同起点，记录该起点所需的最长预测步数。
    max_steps = {start: h for h in HORIZONS for start in origins[h]}
    periods = [
        _period(h, origins[h], series, labels, max_steps, snapshot.version_digest) for h in HORIZONS
    ]
    selected = next(p for p in periods if p["horizon"] == horizon)
    algorithm, reason = (
        selected["recommended_algorithm"],
        selected["reason"] + selected["recommendation_note"],
    )
    if scope["stale"]:
        algorithm = None
        reason = "该车系的末次观测早于数据截止月，仅可查看历史回测。"
    elif algorithm:
        # 最后单独核对模型能否在完整历史上拟合。该步骤不参与选模或回测误差计算。
        try:
            _, issues = _fit(snapshot.version_digest, algorithm, series, horizon)
            if issues:
                reason += "完整历史拟合未收敛，暂不推荐。"
                algorithm = None
        except Exception as exc:
            reason += "完整历史重拟合失败，暂不推荐。" + _failure(algorithm, exc)
            algorithm = None
    # 当前推荐已确定，另用更早的起点检验选模流程，不回写本次赢家。
    for period in periods:
        h = period["horizon"]
        holdout = _holdout(series, labels, h, snapshot.version_digest)
        compare_peer = h == peer.HORIZON and energy_type == peer.ENERGY and holdout.get("metrics")
        if compare_peer and len(series) - h < peer.HISTORY:
            holdout["peer_note"] = (
                "车群季节修正需要至少 17 个月连续记录才能预测，满 20 个月才能留出 3 个月检验。"
            )
        elif compare_peer:
            try:
                fit = calibration(snapshot, labels[-h - 1])
                predicted = peer.predict(np.asarray(series[:-h]), fit)
                holdout["metrics"]["peer"] = forecasting._metrics(
                    np.asarray(holdout["actual"]), predicted
                )
                holdout["predictions"]["peer"] = predicted.tolist()
                holdout["peer_count"] = fit["peers"]
            except ValueError:
                holdout["peer_note"] = "历史车群不足或资料不完整，未计算实验模型的误差。"
        period["holdout"] = holdout
    return {
        "vehicle": str(rows.iloc[0].vehicle),
        "maker": observations[-1]["厂商"],
        "energy_type": energy_type or "全部能源类型",
        "horizon": horizon,
        "history_months": len(series),
        **scope,
        **snapshot.metadata(),
        **_profile(np.asarray(series)),
        "algorithm": algorithm,
        "reason": reason,
        "protocol": _PROTOCOL,
        "periods": periods,
    }
