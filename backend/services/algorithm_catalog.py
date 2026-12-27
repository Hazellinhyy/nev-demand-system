"""公开算法实现、预设参数和本机依赖可用性。"""

from __future__ import annotations

from importlib import import_module, metadata
from platform import python_version

from ..domain.forecasting import peer
from ..domain.forecasting.registry import PRESETS, TREE_NAMES, compare_parameters
from ..domain.research import RESEARCH_ALGORITHMS, AlgorithmSpec


class CatalogItem(AlgorithmSpec):
    implementation: str


MODULES = {
    "scikit-learn": "sklearn.ensemble",
    "statsmodels": "statsmodels.tsa.api",
    "xgboost": "xgboost",
}


def library_versions(packages=()) -> dict:
    versions = {"python": python_version()}
    for package in dict.fromkeys(
        ("numpy", "pandas", "scipy", "statsmodels", "scikit-learn", "xgboost", *packages)
    ):
        for candidate in (package, "xgboost-cpu") if package == "xgboost" else (package,):
            try:
                versions[package] = metadata.version(candidate)
                break
            except metadata.PackageNotFoundError:
                pass
    return versions


def algorithm_catalog() -> dict:
    parameters = compare_parameters()
    items: list[CatalogItem] = []
    for name, (minimum, _, _) in PRESETS.items():
        # 对比评分统一依赖 sklearn.metrics。
        deps = ["numpy", "scikit-learn"]
        if name in {"SARIMA", "Holt-Winters", "ARIMA"}:
            deps.append("statsmodels")
        if name == "XGBoost":
            deps.append("xgboost")
        target = "_recursive_ml" if name in TREE_NAMES else "_predict_named"
        items.append(
            {
                "name": name,
                "kind": "compare",
                "family": "机器学习" if name in TREE_NAMES else "统计时序",
                "implementation": f"backend/domain/forecasting/algorithms.py:{target}",
                "parameters": parameters[name],
                "dependencies": deps,
                "min_train_months": minimum,
            }
        )
    items.append(
        {
            "name": peer.NAME,
            "kind": "single",
            "family": "实验模型 · 新能源汽车 · 3 个月",
            "implementation": "backend/domain/forecasting/peer.py:predict",
            "parameters": dict(peer.PARAMETERS),
            "dependencies": ["numpy", "pandas", "scikit-learn"],
            "min_train_months": peer.HISTORY,
        }
    )
    for spec in RESEARCH_ALGORITHMS:
        items.append(
            {
                "implementation": f"backend/domain/research.py:{spec['kind']}_analysis",
                **spec,
            }
        )
    packages = sorted({dep for item in items for dep in item["dependencies"]})
    versions = library_versions(packages)
    errors = {}
    for dep in packages:
        try:
            module = import_module(MODULES.get(dep, dep.replace("-", "_")))
            if dep == "xgboost" and not hasattr(module, "XGBRegressor"):
                errors[dep] = "缺少 XGBRegressor"
        except Exception as exc:
            errors[dep] = type(exc).__name__
    checked = []
    for item in items:
        deps = item["dependencies"]
        failed = [f"{dep} ({errors[dep]})" for dep in deps if dep in errors]
        checked.append(
            dict(
                item,
                available=not failed,
                reason="依赖加载失败 " + "、".join(failed) if failed else "",
                libraries={dep: versions.get(dep) for dep in deps},
            )
        )
    return {"items": checked, "libraries": versions}
