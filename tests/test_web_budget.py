"""按实际构建的 Vite 依赖图约束冷启动 JS/CSS 体积，gzip 仅作为可复算尺度。"""

import gzip
import json
from pathlib import Path

from backend.core.web_build import require_web_build

WEB = Path(__file__).resolve().parents[1] / "web"
DIST = WEB / "dist"


def _dependencies(manifest: dict, *entries: str) -> set[str]:
    pending = list(entries)
    visited = set()
    files = set()
    while pending:
        key = pending.pop()
        if key in visited:
            continue
        visited.add(key)
        chunk = manifest[key]
        files.add(chunk["file"])
        files.update(chunk.get("css", []))
        pending.extend(chunk.get("imports", []))
    return files


def test_cold_route_budget():
    require_web_build(DIST)
    manifest = json.loads((DIST / ".vite/manifest.json").read_text(encoding="utf-8"))
    views = {path.relative_to(WEB).as_posix() for path in (WEB / "src/views").glob("*.vue")}
    entry = "index.html"
    assert views and views <= set(manifest[entry]["dynamicImports"])
    sizes = {}
    for route in [None, *sorted(views)]:
        files = _dependencies(manifest, entry, *([route] if route else []))
        for name in files - sizes.keys():
            sizes[name] = len(gzip.compress((DIST / name).read_bytes(), compresslevel=6, mtime=0))
        total = sum(sizes[name] for name in files)
        limit = 72 if route is None else 96 if route == "src/views/Overview.vue" else 112
        print(f"{route or entry}  {total:,} bytes gzip  上限 {limit} KiB")
        assert total <= limit * 1024, (route or entry, total, limit)
