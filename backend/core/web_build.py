"""检查 Vite 页面、入口依赖和按需加载的路由资源，不依赖 Node.js。"""

import json
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit


class _Entry(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.mount = False
        self.modules: set[str] = set()
        self.styles: set[str] = set()
        self.preloads: set[str] = set()

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if attributes.get("id") == "app":
            self.mount = True
        if tag == "script" and attributes.get("type") == "module":
            self.modules.add(_relative(attributes.get("src")))
        if tag == "link":
            rel = (attributes.get("rel") or "").split()
            if "stylesheet" in rel:
                self.styles.add(_relative(attributes.get("href")))
            if "modulepreload" in rel:
                self.preloads.add(_relative(attributes.get("href")))


def _relative(url: str | None) -> str:
    if not isinstance(url, str):
        raise ValueError("资源地址缺失")
    parts = urlsplit(url)
    path = PurePosixPath(unquote(parts.path).removeprefix("/web/"))
    if (
        parts.netloc
        or parts.scheme
        or path.is_absolute()
        or ".." in path.parts
        or "\\" in str(path)
        or path.suffix not in {".js", ".css"}
    ):
        raise ValueError(f"资源地址无效 {url!r}")
    return path.as_posix()


def web_build_issue(dist: Path) -> str | None:
    """返回首个缺失或不匹配的构建文件，让命令行和两个页面入口采用相同判断。"""
    filename = "index.html"
    try:
        if not dist.is_dir():
            return "web/dist 目录缺失"
        entry = _Entry()
        if not (dist / filename).is_file():
            return "index.html 缺失或不是文件"
        entry.feed((dist / filename).read_text(encoding="utf-8"))
        entry.close()
        if not entry.mount or not entry.modules or not entry.styles:
            return "index.html 缺少挂载节点、模块入口或样式表"
        filename = ".vite/manifest.json"
        if not (dist / filename).is_file():
            return f"{filename} 缺失或不是文件"
        manifest = json.loads((dist / filename).read_text(encoding="utf-8"))
        if not isinstance(manifest, dict) or not isinstance(manifest.get("index.html"), dict):
            return f"{filename} 缺少页面入口"
        root = manifest["index.html"]
        if (
            not root.get("isEntry")
            or root.get("file") not in entry.modules
            or not set(root.get("css", ())).issubset(entry.styles)
        ):
            return f"{filename} 与 index.html 不匹配"
        resources = entry.modules | entry.styles | entry.preloads
        for chunk in manifest.values():
            if not isinstance(chunk, dict) or not isinstance(chunk.get("file"), str):
                return f"{filename} 缺少资源文件名"
            for key in ("imports", "dynamicImports"):
                if any(name not in manifest for name in chunk.get(key, ())):
                    return f"{filename} 缺少依赖项"
            if chunk["file"].endswith((".js", ".css")):
                resources.add(_relative(chunk["file"]))
            resources.update(_relative(style) for style in chunk.get("css", ()))
        root_dir = dist.resolve()
        for filename in sorted(resources):
            path = dist / filename
            if (
                not path.resolve().is_relative_to(root_dir)
                or not path.is_file()
                or not path.stat().st_size
            ):
                return f"{filename} 缺失、为空或超出构建目录"
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        return f"{filename} 读取失败（{exc}）"
    return None


def require_web_build(dist: Path) -> None:
    if issue := web_build_issue(dist):
        raise RuntimeError(
            f"Vue 构建不完整。{issue}。请在 web 目录依次执行 npm ci 和 npm run build"
        )
