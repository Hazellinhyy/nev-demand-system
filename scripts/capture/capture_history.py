"""逐月访问公开榜单。采集指定车系的排名所在页，并直到该销量的两端均有边界依据。"""

import argparse, csv, math, re
from pathlib import Path
from collections import defaultdict
from playwright.sync_api import sync_playwright
from backend.collection import oweidata as ow
from backend.verification.audit import ROOT, load_json

INPUT = ROOT / "evidence/历史核验输入.csv"


def targets():
    d = defaultdict(dict)
    with INPUT.open(encoding="utf-8-sig", newline="") as f:
        for item in csv.DictReader(f):
            k = item["年月"]
            for rank, n in zip(
                item["涉及排名"].split(" / "), item["排名销量"].split(" / ")
            ):
                d[k][int(rank)] = int(n)
    return d


CATEGORIES = ["carall", "carchina", "carhz", "carhome", "carsuv", "carev"]


def capture(out, months=None, redo=False, full=False, section="carall"):
    if section not in CATEGORIES:
        raise ValueError("未知公开榜单")
    url = ow.SITE.rsplit("/", 1)[0] + "/" + section

    def accepts(req):
        return (
            (req.url == url and req.method == "GET")
            or (req.url == url + "/list" and req.method == "POST")
            or (
                req.url == "https://www.oweidata.com/js/jquery.min.js"
                and req.method == "GET"
            )
        )

    out.mkdir(parents=True, exist_ok=True)
    groups = targets()
    with sync_playwright() as pw:
        b = ow.launch(pw)
        ctx = b.new_context(
            service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai"
        )
        ctx.route(
            "**/*",
            lambda route: (
                route.continue_() if accepts(route.request) else route.abort()
            ),
        )
        pg = ctx.new_page()
        pg.set_default_timeout(20000)
        alerts = []

        def dialog(d):
            alerts.append(d.message[:100])
            d.dismiss()

        pg.on("dialog", dialog)
        init = False
        for month in sorted(months or groups, reverse=True):
            dest = out / (month + ".json")
            if dest.is_file() and not redo and load_json(dest).get("state") == "已读":
                continue
            y, m = month.split("-")
            m = str(int(m)) + "月"
            ranks = groups[month]
            data = dict(
                month=month,
                source=url,
                started=ow.now(),
                targets=sorted(ranks),
                headers=ow.COLUMNS,
                requests=[],
                pages=[],
                chromium=b.version,
            )

            def action(fn, page):
                pg.wait_for_timeout(1500)
                with pg.expect_response(
                    lambda r: r.url == url + "/list" and r.request.method == "POST"
                ) as e:
                    fn()
                code = e.value.status
                data["requests"].append([ow.now(), page, code])
                if code != 200:
                    raise RuntimeError("网页 HTTP " + str(code))
                pg.wait_for_function(
                    "n=>document.querySelector('#crkCur')?.textContent.trim()===String(n) && (!window.jQuery||window.jQuery.active===0)",
                    arg=page,
                )
                if alerts:
                    raise ValueError(alerts[-1])

            def check():
                hint = pg.locator("#yearHint")
                if hint.count() and hint.is_visible() and hint.inner_text().strip():
                    raise PermissionError(hint.inner_text().strip()[:180])
                if (
                    pg.locator("#selYear").input_value() != y
                    or pg.locator("#selMonth").input_value() != m
                ):
                    raise ValueError("年月回退")

            try:
                if not init:
                    alerts.clear()
                    r = pg.goto(url, wait_until="domcontentloaded", timeout=45000)
                    if pg.url != url or r.status != 200:
                        raise RuntimeError("网页 HTTP " + str(r.status))
                    pg.locator("#goPageNum").wait_for()
                    if [
                        s.strip()
                        for s in pg.locator("#list_dt_table thead th").all_inner_texts()
                    ] != ow.COLUMNS:
                        raise RuntimeError("表头异常")
                    init = True
                for k, v in [("#selMonth", m), ("#selYear", y)]:
                    s = pg.locator(k)
                    if s.input_value() != v:
                        action(lambda: s.select_option(value=v), 1)
                check()
                total, size, pages = map(
                    int,
                    re.findall(
                        r"\d+", pg.locator(".pg-info").inner_text().replace(",", "")
                    ),
                )
                if (
                    not 1 <= total <= 3000
                    or size != 20
                    or math.ceil(total / size) != pages
                ):
                    raise ValueError("榜单页数异常")
                data.update(total=total, size=size, count=pages)
                todo = {(i - 1) // size + 1 for i in ranks}
                if section != "carall":
                    todo = {pages}
                    data["targets"] = sorted(set(ranks.values()))
                if full:
                    todo = set(range(1, pages + 1))
                read = set()
                while todo:
                    n = min(todo)
                    todo.remove(n)
                    if n in read:
                        continue
                    if n > pages:
                        raise ValueError("排名超出榜单")
                    if pg.locator("#crkCur").inner_text().strip() != str(n):
                        pg.locator("#goPageNum").fill(str(n))
                        action(lambda: pg.locator(".pg-go button").click(), n)
                    check()
                    if (
                        int(
                            pg.locator("#crkTotal")
                            .inner_text()
                            .strip()
                            .replace(",", "")
                        )
                        != total
                    ):
                        raise ValueError("总数变化")
                    raw = pg.locator("#list_dt_table tbody tr").evaluate_all(
                        "rs=>rs.map(r=>Array.from(r.cells,c=>c.innerText))"
                    )
                    other = pg.locator("#list_dt_table tbody tr").evaluate_all(
                        "rs=>rs.map(r=>['rank','name','num','text','price','time'].map(k=>r.querySelector('.crk-'+k)?.innerText))"
                    )
                    if raw != other:
                        raise ValueError("定位结果不一致")
                    rows = [ow.parse_row(row, month) for row in raw]
                    if [r[1] for r in rows] != list(
                        range((n - 1) * size + 1, min(n * size, total) + 1)
                    ):
                        raise ValueError("分页或排名不符")
                    data["pages"].append(
                        dict(
                            page=n,
                            observed=ow.now(),
                            visible=raw,
                            sha256=ow.digest(rows),
                        )
                    )
                    read.add(n)
                    if (
                        section != "carall"
                        and rows[0][3] <= max(ranks.values())
                        and n > 1
                    ):
                        todo.add(n - 1)
                    if rows[0][3] in ranks.values() and n > 1:
                        todo.add(n - 1)
                    if rows[-1][3] in ranks.values() and n < pages:
                        todo.add(n + 1)
                data["state"] = "已读"
            except Exception as exc:
                data.update(
                    state="年份受限" if isinstance(exc, PermissionError) else "未完成",
                    message=str(exc)[:300],
                )
                init = False
            data["finished"] = ow.now()
            data["sha256"] = ow.digest(data)
            ow.save_json(dest, data)
            print(
                month,
                data["state"],
                data.get("total"),
                [p["page"] for p in data["pages"]],
                data.get("message", ""),
                ow.now(),
                flush=True,
            )
            if any(r[2] in (401, 403, 429) for r in data["requests"]) or re.search(
                "频繁|验证码|登录后|HTTP (401|403|429)", data.get("message", "")
            ):
                break
        b.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, default=ROOT / "data/rechecks/history")
    p.add_argument("--months", nargs="*")
    p.add_argument("--redo", action="store_true")
    p.add_argument("--full", action="store_true")
    p.add_argument("--categories", action="store_true")
    args = p.parse_args()
    if args.categories:
        for section in CATEGORIES[1:]:
            print(section, flush=True)
            capture(
                args.output / section,
                args.months or [m for m in targets() if m.startswith("2026")],
                args.redo,
                args.full,
                section,
            )
    else:
        capture(args.output, args.months, args.redo, args.full)
