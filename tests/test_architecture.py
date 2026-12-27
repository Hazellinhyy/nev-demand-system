"""静态检查后端依赖方向。只解析源码，不导入应用、打开数据库或启动调度器。"""

import ast
from graphlib import CycleError, TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"


@pytest.fixture(scope="module")
def modules():
    sources = {}
    for path in sorted(BACKEND.rglob("*.py")):
        package = ".".join(path.parent.relative_to(BACKEND.parent).parts)
        name = package if path.stem == "__init__" else f"{package}.{path.stem}"
        sources[name] = (package, ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
    assert sources, "未找到后端 Python 源文件"
    return sources


def imports(node, package, modules):
    if isinstance(node, ast.Import):
        for alias in node.names:
            yield alias.name
    elif isinstance(node, ast.ImportFrom):
        base = resolve_name("." * node.level + (node.module or ""), package)
        for alias in node.names:
            # from . import module 指向子模块，from .module import symbol 指向定义模块。
            child = f"{base}.{alias.name}"
            yield child if child in modules else base


@pytest.mark.parametrize(
    ("sources", "forbidden"),
    [
        (
            ("backend.core", "backend.domain", "backend.repositories", "backend.schemas"),
            ("backend.services", "backend.api", "backend.app", "backend.main"),
        ),
        (("backend.services",), ("backend.api", "backend.app", "backend.main")),
        (
            ("backend.api.routers",),
            ("backend.repositories", "backend.db", "backend.core.database", "sqlite3"),
        ),
    ],
    ids=["lower-layers", "services", "routers"],
)
def test_dependency_direction(modules, sources, forbidden):
    def belongs(name, prefixes):
        return any(name == prefix or name.startswith(prefix + ".") for prefix in prefixes)

    # 函数内延迟导入也不能绕过层次边界。
    errors = [
        f"{source}:{node.lineno} → {target}"
        for source, (package, tree) in modules.items()
        if belongs(source, sources)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for target in imports(node, package, modules)
        if belongs(target, forbidden)
    ]
    assert not errors, "发现跨层直接依赖\n" + "\n".join(errors)


def test_no_import_cycles_including_local_imports(modules):
    graph = {
        source: {
            target
            for node in ast.walk(tree)
            for target in imports(node, package, modules)
            if target in modules and target != source
        }
        for source, (package, tree) in modules.items()
    }
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        pytest.fail("包含延迟导入的模块图存在循环依赖\n" + " → ".join(reversed(exc.args[1])))
