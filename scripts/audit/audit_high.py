"""离线重算 45 条高值及同车其他月份，另查江南 TT。没有可靠值时剔除且不补零。"""

import argparse, calendar, json, base64
from pathlib import Path
from scripts.paths import add_report_dir, report_path
from collections import Counter
from backend.domain.high_sales import DIR, rerank
from backend.verification.audit import csv_data, load_json, ROOT
from backend.collection.oweidata import digest, save_json
from backend.domain.history_clean import check_unique
from scripts.audit.audit_groups import original
from scripts.capture.capture_high import manifest, require

CARS = {
    "江南TT": ("众泰汽车", "126005"),
    "RAV4荣放": ("一汽丰田", "57506"),
    "奥丁": ("郑州日产", "57472"),
    "普拉多": ("一汽丰田", "57511"),
    "金刚": ("吉利汽车", "57606"),
    "科鲁兹": ("上汽通用雪佛兰", "58029"),
    "沃尔沃S80L": ("长安沃尔沃", "57982"),
}
CF = {
    "RAV4荣放": "cfrav4",
    "普拉多": "cfprado",
    "科鲁兹": "cfcruz",
    "沃尔沃S80L": "cfs80l",
}
COLS = [
    "核验范围",
    "年月",
    "车型",
    "厂商",
    "车型ID",
    "原排名",
    "原销量",
    "处理",
    "采用销量",
    "整理后排名",
    "依据",
    "结论说明",
    "来源编号",
    "来源链接",
]


def build(out, report_dir=None):
    source = load_json(DIR / "sources.json")
    p = source["pages"]
    require(
        source["digest"] == digest(p) and set(p) == set(manifest()), "取证清单不一致"
    )
    refs = load_json(DIR / "网页补证.json")["references"]
    src = {k: {"url": v["url"], "title": v["detail"]["title"]} for k, v in p.items()}
    src.update({k: {"url": r["url"], "title": r["source"]} for k, r in refs.items()})
    d = {k: v["detail"] for k, v in p.items()}
    for k, v in manifest().items():
        require(
            v[0] == p[k]["url"] == p[k]["final"] and p[k]["status"] == 200,
            "来源地址或响应已变化",
        )
    months = original()
    g = {}
    gi = {}
    for k in (
        "kingkong-343201503",
        "gas1505",
        "kingkong-343201507",
        "kingkong-343201509",
        "gas1512",
        "kingkong-343201603",
        "kingkong-343201605",
        "kingkong-343201607",
        "kingkong-343201609",
        "kingkong-343201612",
    ):
        for label, n in d[k]["rows"]["Kingkong"].items():
            if "-" not in label:
                continue
            a, b = label.split("-")
            m = f"{b}-{list(calendar.month_abbr).index(a):02d}"
            require(g.setdefault(m, n) == n, "月档之间冲突")
            gi[m] = k
    for y in ["2015", "2016"]:
        require(
            sum(g[f"{y}-{i:02d}"] for i in range(1, 13))
            == d["ggeely-king-kong"]["annual"][y],
            "金刚年度不闭合",
        )
    for k, r in refs.items():
        if r["model"] != "金刚" or k == "boc1501":
            continue
        require(g[r["month"]] == r["sales"], k + " 销量不一致")
        if "ytd" in r:
            require(
                sum(
                    v
                    for m, v in g.items()
                    if m[:4] == r["month"][:4] and m <= r["month"]
                )
                == r["ytd"],
                k + " 累计不一致",
            )
    for i in range(4, 8):
        n, prev, total = d[f"ph150{i}"]["rows"]["吉利金刚"]
        require(
            [
                g[f"2015-0{i}"],
                g[f"2015-0{i - 1}"],
                sum(g[f"2015-0{j}"] for j in range(1, i + 1)),
            ]
            == [n, prev, total],
            "金刚凤凰月档",
        )
    require(
        g["2016-05"] == d["sohu"]["sales"] and g["2016-07"] == d["dfcf"]["sales"],
        "新闻和公告不一致",
    )
    suvs = {}
    for j in range(24):
        k = "soc" + str(46544 + 20 * j)
        s = d[k]
        require(s["month"] == f"{2015 + j // 12}-{j % 12 + 1:02d}", "月份错误")
        suvs[s["month"]] = k

    def soc(k, r):
        hits = [z[3] for z in d[k]["targets"] if z[1] == r[4] and z[2] == r[2]]
        require(len(hits) <= 1 and d[k]["month"] == r[0], "榜单错配")
        return hits[0] if hits else None

    def od(i):
        k = suvs[f"2015-0{i}"]
        return next(x[3] for x in d[k]["targets"] if x[2] == "奥丁")

    ph4 = d["ph1504"]["rows"]["东风奥丁"]
    ph5 = d["ph1505"]["rows"]["东风奥丁"]
    choices = [od(1), ph4[2] - ph4[0] - ph4[1] - od(1), od(3), od(4), ph5[0]]
    require(
        sum(choices) == ph5[2] == d["gdongfeng-oting"]["annual"]["2015"]
        and choices[2:4] == ph4[:2][::-1],
        "奥丁累计不一致",
    )

    def monthcode(m):
        return calendar.month_abbr[int(m[-2:])] + "-" + m[:4]

    tt = refs["ttmonth"]
    for year, seq in tt["monthly"].items():
        require(
            len(seq) == 12
            and sum(v for v in seq if v is not None) == tt["annual"][year],
            "江南 TT 月表合计不符",
        )
    require(
        refs["tt2016"]["ytd"] == tt["annual"]["2016"]
        and refs["tt2016"]["sales"] == tt["monthly"]["2016"][-1],
        "江南 TT 年表不符",
    )

    def resolve(r):
        m, rank, car, old, maker, price, vid = r
        require((maker, str(vid)) == CARS[car], "车系与厂商编号发生变化")
        y, mo = m.split("-")
        n = int(mo)
        j = (int(y) - 2015) * 12 + n - 1
        key = suvs[m]
        if car == "江南TT":
            v = tt["monthly"][y][n - 1]
            require(v is not None, "未找到江南 TT 月销量")
            keys = ["ttmonth"]
            if y == "2015":
                keys += ["tt" + str(3 * ((n + 2) // 3))]
            elif n <= 3:
                keys += ["tt163"]
            elif 6 <= n <= 8:
                keys += ["tt168"]
            if len(keys) > 1:
                vals = d[keys[-1]]["rows"]["Jiangnan Alto"]
                require(
                    vals[monthcode(m)] == v and vals[y + " Total"] == tt["annual"][y],
                    "江南奥拓与江南 TT 不一致",
                )
            if y == "2016":
                keys += ["tt2016"]
            reason = f"按江南 TT（江南奥拓）单列口径，年月表相符，全年 {tt['annual'][y]:,} 辆。未合并单列的电动版。"
            if y == "2015" and 3 <= n <= 7:
                ph = "ph150" + str(max(4, n))
                keys.append(ph)
                require(d[ph]["rows"]["江南奥拓"][int(n == 3)] == v, "凤凰汽车数据不符")
                reason += "凤凰汽车月表也相符。"
            aux = "soc" + str(46553 + j * 20)
            if aux in d:
                other = soc(aux, r)
                require(other is not None, "江南 TT 分榜未列")
                keys.append(aux)
                reason += (
                    "So.Car 同月数值相同。"
                    if other == v
                    else f"So.Car 列 {other:,} 辆，单列车型月表与全年统计、另一份月档相符，采用后者。"
                )
            return v, "ChinaMobil · 江南 TT", reason, keys
        if car in CF:
            k = CF[car]
            v = d[k]["monthly"][y][n - 1]
            if car == "沃尔沃S80L":
                b = "volvo-s80l-852015" + f"{3 * ((n + 2) // 3):02d}"
                require(
                    d[b]["rows"]["Volvo S80L"][monthcode(m)] == v
                    and sum(d[k]["monthly"][y]) == 2975,
                    "S80L",
                )
                keys = [k, b]
                reason = "中国市场长轴版月表与车型存档一致，全年 2,975 辆。"
                if n == 11:
                    require(v == refs["cm"]["sales"], "S80L 月表不一致")
                    keys.append("cm")
                    reason += "ChinaMobil 11 月表第 284 位也是 567 辆。"
                if 4 <= n <= 7:
                    ph = "ph150" + str(n)
                    require(d[ph]["rows"]["沃尔沃S80L"][0] == v, "凤凰 S80L 不符")
                    keys.append(ph)
                return v, "CarFigures · S80L 中国月表", reason, keys
            if car == "科鲁兹":
                if v == old:
                    return v, "CarFigures", "中国车型月表与原值一致。", [k]
                key = "soc" + str(46544 + j * 20 + 4)
            require(v == soc(key, r), m + car + " 两个来源销量不一致")
            return (
                v,
                "CarFigures + So.Car",
                "按中国市场月表和同月同厂车型榜交叉核对。",
                [k, key],
            )
        if car == "奥丁":
            sc = soc(key, r)
            if m <= "2015-05":
                x = "oting-619201502" if n <= 2 else "oting-619201505"
                v = choices[n - 1]
                require(v == d[x]["rows"]["Oting"][monthcode(m)], "奥丁存档未通过")
                why = "1 至 5 月分别为 1、39、52、2、1 辆，合计与全年 95 辆相同。"
                if n == 2:
                    why += "So.Car 报 38。凤凰 4 月累计 94 减去其余三月的 1、52、2 得 39，另一月档也为 39。"
                if n == 5:
                    why += "So.Car 未列。凤凰汽车 5 月榜单第 111 位与另一月档相符。"
                return (
                    v,
                    "凤凰汽车 · 月榜与累计核对",
                    why,
                    [key, "soc46544", "ph1504", "ph1505", x, "gdongfeng-oting"],
                )
            end = next(
                t
                for t in ("201509", "201512", "201602", "201605", "201608")
                if t >= y + mo
            )
            x = "oting-619" + end
            group = d[x]["rows"]
            require(sc is None and "Oting" not in group, "发现新的奥丁证据，须重新核对")
            maker_total = group["Zhengzhou-Nissan"][monthcode(m)]
            year_total = group["Zhengzhou-Nissan"][y + " Total"]
            require(old > year_total >= maker_total, "厂商对照不成立")
            return (
                None,
                "无有效车型月值",
                f"So.Car 当月 SUV 榜未列奥丁。另一存档只列厂家，当月 {maker_total:,} 辆、全年 {year_total:,} 辆，不能用作车型销量。",
                [key, x, "gdongfeng-oting"],
            )
        sk = "soc" + str(46551 + j * 20)
        other = soc(sk, r)
        keys = [gi[m], "ggeely-king-kong", sk]
        v = g[m]
        if m in ("2015-01", "2015-02"):
            keys += ["boc1501", "ph1504"]
            return (
                None,
                "无法拆分同口径月值",
                f"原值已超过 GCBC 车型全年总数。So.Car 为 {other:,} 辆，车型月档为 {v:,} 辆，中银一月列 8,123 辆。仅能从累计数确认一种口径下的两月合计，故不填单月。",
                keys,
            )
        if m in ("2015-03", "2015-04", "2015-05", "2015-06", "2015-07"):
            keys += ["ph150" + str(max(4, n))]
            main = "凤凰汽车 · 车型月表"
            note = "凤凰当月或上月栏与车型月档一致，累计量也吻合。"
        elif m == "2015-10":
            keys += ["x1509", "x1511"]
            require(
                v
                == refs["x1511"]["ytd"] - refs["x1511"]["sales"] - refs["x1509"]["ytd"],
                "10月累计差额不一致",
            )
            main = "累计差额与月档"
            note = "由 11 月累计减 11 月、9 月累计，所得数值与月档一致。"
        elif m == "2016-02":
            keys += ["s1601", "s1603", "boc1604"]
            require(
                v == refs["boc1604"]["ytd"] - sum(refs[t]["sales"] for t in keys[-3:]),
                "金刚二月",
            )
            main = "累计差额与月档"
            note = "一至四月累计扣除一、三、四月，所得数值与月档一致。"
        elif m == "2016-10":
            keys += [
                "kingkong-343201609",
                "kingkong-343201607",
                "kingkong-343201603",
                "boc1604",
                "s1606",
                "s1608",
                "s1609",
            ]
            require(
                v
                == d["ggeely-king-kong"]["annual"][y]
                - refs["s1606"]["ytd"]
                - sum(g[f"2016-{i:02d}"] for i in [7, 8, 9, 11, 12]),
                "金刚十月",
            )
            main = "全年差额与月档"
            note = "全年减去上半年和其余五个月的销量，差额与月档相符。"
        elif m in ("2016-11", "2016-12"):
            require(v == old, "历史锚点有变")
            main = "原表 · 月度存档"
            note = "该月与所选年度口径一致。"
        else:
            k = next(
                k for k, z in refs.items() if z["model"] == car and z["month"] == m
            )
            keys += [k]
            main = refs[k]["source"]
            note = "公开月度资料与车型月档一致。"
            if m == "2016-05":
                keys += ["sohu"]
            if m == "2016-07":
                keys += ["dfcf"]
        if other != v:
            note += f"So.Car 为 {other:,} 辆。采用与 GCBC 年表及同期月度资料相符的序列，未取平均。"
        return v, main, note, keys

    plan = {}
    reports = []
    ranks = []
    summ = []
    for m in sorted(suvs):
        raw = months[m]
        edits = []
        records = []
        for r in raw:
            if r[2] not in CARS:
                continue
            v, label, note, keys = resolve(r)
            state = "剔除" if v is None else ("一致" if v == r[3] else "修正")
            idx = list(dict.fromkeys(keys))
            records.append(
                [
                    "原45条"
                    if r[3] >= 100000
                    else ("单列江南TT" if r[2] == "江南TT" else "同车延伸"),
                    m,
                    r[2],
                    r[4],
                    r[6],
                    r[1],
                    r[3],
                    state,
                    "" if v is None else v,
                    "",
                    label,
                    note,
                    " ".join(idx),
                    " | ".join(src[k]["url"] for k in idx),
                ]
            )
            if state != "一致":
                edits.append(
                    dict(key=[r[2], r[4], str(r[6])], old=r[3], new=v, rank=r[1])
                )
        patch = {"before": digest(raw), "edits": edits, "notes": {}}
        final = rerank(raw, patch)
        check_unique(final)
        patch["after"] = digest(final)
        newpos = {r[2]: r[1] for r in final if r[2] in CARS}
        for rec in records:
            rec[9] = newpos.get(rec[2], "")
            if rec[7] == "修正":
                patch["notes"][str(rec[9])] = "历史销量复核 · " + rec[10]
        plan[m] = patch
        reports += records
        summ.append(
            [
                m,
                len(raw),
                len(final),
                sum(r[3] for r in raw),
                sum(r[3] for r in final),
                sum(r[7] == "修正" for r in records),
                sum(r[7] == "剔除" for r in records),
            ]
        )
        oldrank = {(r[2], r[4]): r for r in raw}
        for f in final:
            o = oldrank[f[2], f[4]]
            if o != f:
                ranks.append([m, f[2], f[4], o[1], f[1], o[3], f[3]])
    first = [r for r in reports if r[0] == "原45条"]
    extra = [r for r in reports if r[0] == "单列江南TT"]
    six = [r for r in reports if r[0] != "单列江南TT"]
    require(
        len(extra) == 21 and sum(r[7] == "修正" for r in extra) == 9, "江南 TT 数量不符"
    )
    require(
        len(six) == 122
        and len(first) == 45
        and sum(r[7] == "修正" for r in first) == 37
        and sum(r[7] == "剔除" for r in first) == 8,
        "目标组数量不符",
    )
    out.mkdir(exist_ok=True, parents=True)
    save_json(
        out / "decisions.json",
        dict(months=plan, evidence=source["digest"], crosschecks=digest(refs)),
    )
    for f, cols, items in [
        ("45条高值核验.csv", COLS, first),
        ("六车型逐月核验.csv", COLS, six),
        ("江南TT核验.csv", COLS, extra),
        ("全部销量复核明细.csv", COLS, reports),
        (
            "月度变动.csv",
            ["年月", "原条数", "正式条数", "原合计", "正式合计", "修正数", "剔除数"],
            summ,
        ),
        (
            "重排位置.csv",
            ["年月", "车型", "厂商", "原名次", "整理名次", "原销量", "正式销量"],
            ranks,
        ),
    ]:
        (out / f).write_bytes(csv_data([cols] + items))
    print(
        digest(load_json(out / "decisions.json")),
        Counter((r[0], r[7]) for r in reports),
        "delta",
        sum(r[4] - r[3] for r in summ),
        "45",
        sum(r[6] for r in first),
        sum(r[8] or 0 for r in first),
    )
    template = ROOT / "docs/high_template.html"
    if template.exists():
        page = template.read_text(encoding="utf8")
        for tag, value in [
            ("DATA", [r[:13] for r in reports]),
            ("LINKS", src),
            ("MONTHS", summ),
        ]:
            page = page.replace(
                "/*" + tag + "*/",
                json.dumps(value, ensure_ascii=False).replace("<", r"\u003c"),
            )
        for tag, f in [("CSV", "45条高值核验.csv"), ("ALL", "全部销量复核明细.csv")]:
            page = page.replace(
                "/*" + tag + "*/", base64.b64encode((out / f).read_bytes()).decode()
            )
        report_path(report_dir or out, "历史销量_45条高值核验.html").write_text(
            page, encoding="utf8"
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, default=ROOT / "data/rechecks/high-audit")
    add_report_dir(p)
    args = p.parse_args()
    build(args.output, args.report_dir)
