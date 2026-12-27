"""读取 45 条极值的公开月榜、年表、报道。在线复采写至独立目录，绝不改写样本。"""

import argparse
import calendar
import hashlib
import json
import os
import re
import time
from pathlib import Path

from lxml import html

from backend.collection.oweidata import digest, now, save_json
from backend.verification.audit import ROOT

SOURCE = ROOT / "evidence/high_sales"


def require(ok, note):
    if not ok:
        raise ValueError(note)


def manifest():
    src = {}
    for j in range(24):
        month = f"{2015 + j // 12}-{1 + j % 12:02d}"
        choices = [("SUV", 0)]
        if j in (0, 1, 2, 4, 5, 7, 13, 14, 19):
            choices.append(("A00-Sedan", 9))
        choices.append(("A0-Sedan", 7))
        if j in (2, 13, 14, 15, 16, 19, 23):
            choices.append(("A-Sedan", 4))
        if j == 10:
            choices.append(("C-Sedan", 14))
        for cat, offset in choices:
            page = str(46544 + j * 20 + offset)
            src["soc" + page] = [
                "https://www.so.car/news/" + page + "/",
                "so",
                month,
                cat,
            ]
    for slug, brand, label in [
        ("rav4", "toyota", "Toyota RAV4"),
        ("prado", "toyota", "Toyota Prado"),
        ("s80l", "volvo", "Volvo S80L"),
        ("cruz", "chevrolet", "Chevrolet Cruz"),
    ]:
        src["cf" + slug] = [
            "https://carfigures.com/china-market-brand/" + brand + "/" + slug,
            "cf",
            label,
        ]
    for j, s in enumerate(("7dO5IgT7snp", "7dO5IgT7spr", "7dO6EYAwr40", "7dO7BPWZ3HP"), 4):
        src["ph150" + str(j)] = ["https://auto.ifeng.com/c/" + s, "ph", j]
    for slug, label in [
        ("dongfeng-oting", "Dongfeng Oting"),
        ("geely-king-kong", "Geely King Kong"),
    ]:
        src["g" + slug] = [
            f"https://www.goodcarbadcar.net/{slug}-sales-figures/",
            "gc",
            label,
        ]
    for model, items in [
        (
            "oting-619",
            ("201502", "201505", "201509", "201512", "201602", "201605", "201608"),
        ),
        (
            "kingkong-343",
            (
                "201503",
                "201505",
                "201507",
                "201509",
                "201512",
                "201603",
                "201605",
                "201607",
                "201609",
                "201612",
            ),
        ),
        ("volvo-s80l-85", ("201503", "201506", "201509", "201512")),
        ("cruze-504", ("201503", "201603", "201605", "201612")),
        (
            "prado-588",
            ("201506", "201512", "201601", "201604", "201606", "201608", "201610"),
        ),
    ]:
        for ym in items:
            k = {"kingkong-343201505": "gas1505", "kingkong-343201512": "gas1512"}.get(
                model + ym, model + ym
            )
            src[k] = [
                f"https://autonews.gasgoo.com/autosales/model/{model}/{ym[:4]}/{int(ym[4:])}.html",
                "compare",
                ym,
                "Volvo S80L" if model.startswith("volvo") else model.split("-")[0].title(),
            ]
    for year, seq in [(2015, (3, 6, 9, 12)), (2016, (3, 8))]:
        for month in seq:
            k = ("tt" if year == 2015 else "tt16") + str(month)
            src[k] = [
                f"https://autonews.gasgoo.com/autosales/model/jiangnan-alto-632/{year}/{month}.html",
                "compare",
                f"{year}{month:02d}",
                "Jiangnan Alto",
            ]
    src["sohu"] = ["https://auto.sohu.com/20160607/n453386685.shtml", "press"]
    src["dfcf"] = [
        "https://pdf.dfcfw.com/pdf/H3_AP201608040016911796_1.pdf?1472682093000.pdf=",
        "pdf",
    ]
    return src


def number(s):
    if not re.fullmatch(r"\d+|\d{1,3}(,\d{3})+", s):
        raise ValueError("销量不是整数")
    return int(s.replace(",", ""))


def parse(b, info):
    url, kind, *args = info
    if kind == "pdf":
        import io

        from pypdf import PdfReader

        pdf = PdfReader(io.BytesIO(b))
        body = "".join(pdf.pages[1].extract_text().split())
        require("吉利汽车7月份" in body and "2016" in body, "PDF 日期或车型不符")
        v = re.findall(r"新金刚销售(\d+)辆", body)
        require(len(v) == 1, "金刚销量未唯一定位")
        return dict(
            title="吉利汽车跟踪报告，第 2 页",
            month="2016-07",
            model="新金刚",
            sales=int(v[0]),
        )
    doc = html.fromstring(b.decode("gb18030" if kind == "press" else "utf-8", errors="replace"))
    title = doc.xpath("normalize-space(//title)")

    def cells(row):
        return [x.xpath("normalize-space()") for x in row.xpath("./td|./th")]

    nodes = doc.xpath("//tr")
    if kind == "press":
        body = doc.xpath("normalize-space(//body)")
        require("吉利5月销量" in title and "2016年5月" in body, "搜狐月份")
        v = re.findall(r"金刚\s*([\d,]+)辆", body)
        require(len(v) == 1, "搜狐金刚")
        return dict(title=title, month="2016-05", model="金刚", sales=number(v[0]))
    table = [cells(x) for x in nodes]
    require(table, "没有公开表格")
    if kind == "so":
        month, cat = args
        label = month[:4] + "年" + str(int(month[5:])) + "月"
        require(
            title.startswith(label + cat + "销量")
            and table[0][0:3] == [cat, "厂商", "车型"]
            and table[0][3].startswith(label + "销量"),
            "So.Car 年月或类别错位",
        )
        keys = {
            ("众泰汽车", "江南TT"),
            ("一汽丰田", "RAV4荣放"),
            ("一汽丰田", "普拉多"),
            ("吉利汽车", "金刚"),
            ("上汽通用雪佛兰", "科鲁兹"),
            ("郑州日产", "奥丁"),
            ("长安沃尔沃", "沃尔沃S80L"),
        }
        picked = []
        require(len(table) > 1, "月榜为空")
        for i, row in enumerate(table[1:], 1):
            require(len(row) == 9 and int(row[0]) == i, "榜单行不连续")
            if tuple(row[1:3]) in keys:
                picked.append([i, row[1], row[2], number(row[3]), row[4]])
        return dict(
            title=title,
            month=month,
            header=table[0][:5],
            count=len(table) - 1,
            targets=picked,
        )
    if kind == "cf":
        require(
            args[0] in title
            and "China" in title
            and table[0] == ["Year", *list(calendar.month_abbr)[1:]],
            "CarFigures 车型、市场或月份列",
        )
        out = {}
        for row in table:
            if len(row) == 13 and row[0] in ["2015", "2016"] and "-" not in row:
                require(row[0] not in out, "重复年度")
                out[row[0]] = [number(v) for v in row[1:]]
        require(out, "年度表未读到")
        return dict(title=title, monthly=out)
    if kind == "gc":
        require(args[0] in title and table[0] == ["Year", "Units Sold"], "年表列名")
        return dict(
            title=title,
            annual={r[0]: number(r[1]) for r in table if r[0] in ("2015", "2016")},
        )
    if kind == "ph":
        n = args[0]
        hits = {}
        for node, row in zip(nodes, table):
            if len(row) == 5 and row[1] in (
                "江南奥拓",
                "吉利金刚",
                "东风奥丁",
                "丰田RAV4",
                "沃尔沃S80L",
            ):
                cap = node.xpath("normalize-space(ancestor::table[1]//tr[1])")
                require(
                    cap.startswith(f"2015年{n}月") and row[1] not in hits,
                    "凤凰汽车日期或重复",
                )
                hits[row[1]] = [number(i) for i in row[2:5]]
        require("吉利金刚" in hits, "凤凰车型")
        return dict(title=title, month=f"2015-{n:02d}", rows=hits)
    if kind == "compare":
        ym, model = args
        y, mon = int(ym[:4]), int(ym[4:])
        require(
            model in title
            and table[0][1] == calendar.month_abbr[mon] + "-" + str(y)
            and len(table[0]) == 5,
            "英文存档月份",
        )
        found = {}
        for row in table[1:]:
            if row[0] in (model, "Zhengzhou-Nissan") and len(row) == 5:
                found[row[0]] = {
                    k: number(v) for k, v in zip(table[0][1:], row[1:]) if v not in ("", "-", "--")
                }
        require(found, "未见车型或厂家")
        return dict(title=title, rows=found)
    raise ValueError(kind)


def capture(dest, cache=None):
    import httpx

    dest.mkdir(exist_ok=True, parents=True)
    data = {}
    for k, info in manifest().items():
        url = info[0]
        if cache:
            meta = json.loads((cache / (k + ".json")).read_text())
            raw = (cache / (k + (".pdf" if k == "dfcf" else ".htm"))).read_bytes()
        else:
            for i in range(2):
                time.sleep(1.8 + 3 * i)
                try:
                    resp = httpx.get(url, proxy=os.getenv("HTTPS_PROXY"), timeout=35)
                except httpx.TransportError:
                    if not i:
                        continue
                    raise
                if resp.status_code in {502, 503, 504} and not i:
                    continue
                resp.raise_for_status()
                break
            else:
                raise RuntimeError(f"{k} 采集重试次数耗尽")
            raw = resp.content
            meta = dict(
                url=url,
                final=str(resp.url),
                fetched=now(),
                status=resp.status_code,
                sha256=hashlib.sha256(raw).hexdigest(),
            )
        require(
            meta["url"] == meta["final"] == url
            and meta["status"] == 200
            and meta["sha256"] == hashlib.sha256(raw).hexdigest(),
            k + " 响应错误",
        )
        try:
            data[k] = dict(**meta, detail=parse(raw, info))
        except Exception as e:
            raise ValueError(k + " " + str(e)) from e
        print(k, data[k]["detail"]["title"], flush=True)
        if not cache:
            save_json(dest / (k + ".json"), data[k])
    save_json(dest / "sources.json", {"pages": data, "digest": digest(data)})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path)
    p.add_argument("--output", type=Path, default=ROOT / "data/rechecks/high")
    args = p.parse_args()
    capture(args.output, args.cache)
