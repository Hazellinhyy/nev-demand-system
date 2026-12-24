"""重新读取鸥维 5 月榜。对浏览器渲染的六个可见字段做独立复核，保留原始文本。"""

import argparse
from pathlib import Path
from playwright.sync_api import sync_playwright
from backend.collection import oweidata as ow
from backend.verification.audit import check_source, ROOT


def capture(folder, month="2026-05"):
    folder.mkdir(exist_ok=True, parents=True)
    out = dict(
        month=month,
        source=ow.SITE,
        started=ow.now(),
        expected=ow.TARGETS.get(month),
        total=None,
        pages=[],
        requests=[],
        rows=[],
        complete=False,
        unpublished=False,
        step="打开网页",
        error=None,
    )
    with sync_playwright() as p:
        b = ow.launch(p)
        try:
            ctx = b.new_context(
                service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai"
            )
            ctx.route(
                "**/*",
                lambda route: (
                    route.continue_() if ow.allowed(route.request) else route.abort()
                ),
            )
            page = ctx.new_page()
            out["chromium"] = b.version

            def record(state):
                n = state["pages"][-1]["page"]
                # 按网页的字段样式逐列提取文本，独立于按位置解析的 parse_row。
                t = page.locator("#list_dt_table tbody")
                classes = ["rank", "name", "num", "text", "price", "time"]
                cols = {cl: t.locator(".crk-" + cl).all_inner_texts() for cl in classes}
                if {len(col) for col in cols.values()} != {t.locator("tr").count()}:
                    raise ValueError("网页字段不完整")
                state.setdefault("display", []).append(cols)
                print(n, len(state["rows"]), ow.now(), flush=True)

            ow.read_month(page, out, record)
            out["finished"] = ow.now()
            check_source(out, month)
            ow.save_json(folder / f"{month}_独立复采.json", out)
        finally:
            b.close()
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=ROOT / "data/rechecks" / ("may_" + ow.now().replace(":", "-"))
    )
    out = parser.parse_args().output
    for m in ["2026-05", "2026-04"]:
        capture(out, m)
