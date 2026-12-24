"""复核太平洋汽车两款车型 2023 年月度表。只提取公开页可见的 12 个月销量。"""

import argparse
import re
from pathlib import Path
from playwright.sync_api import sync_playwright, Error
from backend.collection.retry import transient
from backend.collection import oweidata as ow
from backend.verification.audit import ROOT

SOURCES = {
    "奕泽IZOA": "https://www.pcauto.com.cn/jxwd/4729/47291464.html",
    "红旗H5": "https://m.pcauto.com.cn/x/5105/51055908.html",
}


def collect(out):
    data = {}
    with sync_playwright() as pw:
        b = ow.launch(pw)
        try:
            ctx = b.new_context(
                service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai"
            )
            ctx.route(
                "**/*",
                lambda route: (
                    route.continue_()
                    if route.request.resource_type == "document"
                    and route.request.url in SOURCES.values()
                    else route.abort()
                ),
            )
            for car, url in SOURCES.items():
                for attempt in range(2):
                    page = ctx.new_page()
                    page.wait_for_timeout(3500 if attempt else 1800)
                    try:
                        req = page.goto(
                            url, wait_until="domcontentloaded", timeout=45000
                        )
                        if not attempt and req and transient("", req.status):
                            page.close()
                            continue
                        break
                    except Error as exc:
                        page.close()
                        if attempt or not transient(exc):
                            raise
                body = page.locator("body").inner_text()
                if (
                    not req
                    or req.status != 200
                    or page.url != url
                    or (car + "销量同比数据") not in body
                    or "年月 一 二 三 四 五 六 七 八 九 十 十一 十二"
                    not in " ".join(body.split())
                ):
                    raise ValueError(car + " 页面或身份异常")
                r = [
                    line.split()
                    for line in body.splitlines()
                    if re.match("^2023年\\s", line.strip())
                ]
                if (
                    len(r) != 1
                    or len(r[0]) != 13
                    or not all(x.isdigit() for x in r[0][1:])
                ):
                    raise ValueError(car + " 未读到完整 12 个月")
                data[car] = dict(
                    url=url,
                    accessed=ow.now()[:10],
                    status=req.status,
                    year=2023,
                    monthly=list(map(int, r[0][1:])),
                )
                page.close()
                print(car, data[car]["monthly"])
        finally:
            b.close()
    out.parent.mkdir(exist_ok=True, parents=True)
    ow.save_json(out, data)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, default=ROOT / "data/rechecks/pcauto.json")
    collect(p.parse_args().output)
