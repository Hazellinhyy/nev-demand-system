from __future__ import annotations

import math

import numpy as np


def _metrics(actual: np.ndarray, pred: np.ndarray) -> dict:
    """计算统一多模型对比实验的 MAE、RMSE、MAPE（仅非零真实值）与 sMAPE。"""
    from sklearn.metrics import mean_absolute_error, mean_squared_error

    nz = actual != 0
    return {
        "mae": round(float(mean_absolute_error(actual, pred)), 3),
        "rmse": round(float(np.sqrt(mean_squared_error(actual, pred))), 3),
        "mape": round(float(np.mean(np.abs((actual[nz] - pred[nz]) / actual[nz])) * 100), 3)
        if nz.any()
        else None,
        "smape": round(
            float(
                np.mean(2 * np.abs(pred - actual) / (np.abs(actual) + np.abs(pred) + 1e-9)) * 100
            ),
            3,
        ),
    }


def single_forecast_metrics(
    actual: np.ndarray,
    pred: np.ndarray,
    test_size: int,
    validation_model: str,
) -> dict:
    """计算单车预测留出验证集的 MAE、RMSE、MAPE 与 sMAPE（保留两位小数，与原有口径严格一致）。"""
    from sklearn.metrics import mean_absolute_error, mean_squared_error

    mae = float(mean_absolute_error(actual, pred))
    rmse = float(math.sqrt(mean_squared_error(actual, pred)))
    nz = actual != 0
    mape = float(np.mean(np.abs((actual[nz] - pred[nz]) / actual[nz])) * 100) if nz.any() else None
    smape = float(np.mean(200 * np.abs(pred - actual) / (np.abs(actual) + np.abs(pred) + 1e-9)))
    return {
        "mae": round(mae, 2),
        "rmse": round(rmse, 2),
        "mape": round(mape, 2) if mape is not None else None,
        "smape": round(smape, 2),
        "test_months": int(test_size),
        "validation_model": validation_model,
    }
