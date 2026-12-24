"""按官方报价目录中的真实配置编号定位年款。每页覆盖多个配置，实际编号去重。"""

import asyncio
import gzip
import hashlib
import json
import re
import time
from collections import Counter, defaultdict

import aiohttp

from .retry import transient
from .full_catalog import read, save
from .oweidata import digest, now
from ..domain.param_data import catalog_map, key, load_fixture, read_clean


def directory(folder):
    current = folder / "catalogue.json"
    cat = catalog_map(
        json.loads(current.read_text(encoding="utf8"))
        if current.exists()
        else load_fixture("catalogue")
    )
    rows = []
    for p in sorted((folder / "sale").glob("*.json.gz")):
        d = read(p)
        sid = d["series_id"]
        for spec, trim, price in d.get("rows", []):
            rows.append(
                (sid, str(spec), cat[sid][1] + " " + trim, price, "停售", d["url"])
            )
    for p in sorted((folder / "brands2").glob("*_*.json.gz")):
        d = read(p)
        for sid, spec, trim, price in d.get("rows", []):
            if sid in cat:
                rows.append(
                    (sid, spec, cat[sid][1] + " " + trim, price, "在售", d["url"])
                )
    return rows


def plan(rows, all_years=False):
    raw = read_clean()
    next(raw)
    full = set()
    suffix = Counter()
    sy = set()
    for r in raw:
        n = key(r[0])
        full.add(n)
        m = re.search(r"(?:19|20)\d\d款", n)
        if m:
            suffix[n[m.start() :]] += 1
            sy.add(n[: m.end()])
    groups = defaultdict(list)
    for sid, i, n, price, status, _ in rows:
        k = key(n)
        m = re.search(r"(?:19|20)\d\d款", k)
        price_priority = (
            0
            if k in full
            else (
                1
                if m and k[: m.end()] in sy
                else (2 if m and suffix[k[m.start() :]] == 1 else 4)
            )
        )
        z = (sid, "在售" if status == "在售" else (m[0] if m else "不明"))
        groups[z].append((price_priority, i))
    chosen = []
    for (sid, yr), opts in groups.items():
        pr, i = min(opts)
        if yr == "在售":
            chosen.append((0 if pr < 2 else 3, "series", sid))
        elif pr < 3 or all_years:
            chosen.append((pr, "spec", i))
    return list(dict.fromkeys((kind, i) for _, kind, i in sorted(chosen)))


def url(kind, i):
    if kind not in ("series", "spec") or not re.fullmatch("[0-9]{1,10}", i):
        raise ValueError("编号错误")
    return f"https://car.autohome.com.cn/config/{kind}/{i}.html"





def pending_page(folder, k, i):
    path = folder / f"{k}_{i}.json.gz"
    if not path.exists():
        return True
    try:
        meta = read(path)
        if meta.get("error"):
            # 上一轮未成功时允许用户续跑一次。明确的访问限制不能在后台重放。
            return (
                meta.get("http") not in (401, 403, 429, 301, 302, 404, 410)
                and "验证" not in meta["error"]
            )
        if meta.get("url") != url(k, i) or not meta.get("ids"):
            return True
        if meta.get("sha256") != digest(
            {a: b for a, b in meta.items() if a != "sha256"}
        ):
            return True
        html = folder / f"{k}_{i}.html.gz"
        return not html.exists() or hashlib.sha256(
            gzip.decompress(html.read_bytes())
        ).hexdigest() != meta.get("html_sha256")
    except (ValueError, OSError, EOFError, KeyError):
        return True


def alternatives(rows, jobs, folder):
    """停产配置页不可读或编号不符时，每个车系年款只尝试一个不同的目录编号。"""
    groups = defaultdict(list)
    lookup = {}
    for sid, code, n, _, status, _ in rows:
        yr = re.search(r"(?:19|20)\d\d款", n)
        if status == "停售" and yr:
            key_ = (sid, yr[0])
            groups[key_].append(code)
            lookup[code] = key_
    extra = []
    for kind, i in jobs:
        path = folder / f"{kind}_{i}.json.gz"
        if kind != "spec" or i not in lookup or not path.exists():
            continue
        d = read(path)
        if d.get("error") not in ("配置表不可读", "与请求配置不符", "空配置表"):
            continue
        other = next((item for item in groups[lookup[i]] if item != i), None)
        if other:
            extra.append(("spec", other))
    return list(dict.fromkeys(extra))


async def collect_config(
    folder, jobs, workers=3, pause=0.38, notify=print, stop=lambda: False
):
    folder.mkdir(exist_ok=True, parents=True)
    todo = [(k, i) for k, i in jobs if pending_page(folder, k, i)]
    notify(f"本轮排队 {len(todo)} 页")
    lock = asyncio.Lock()
    last = 0
    count = Counter()
    done = 0
    halted = False
    attempts = Counter()

    async def run():
        nonlocal halted, last, done
        while todo and not stop() and not halted:
            k, i = todo.pop(0)
            tag = k + "_" + i
            async with lock:
                await asyncio.sleep(max(0, pause + last - time.monotonic()))
                if halted or stop():
                    return
                last = time.monotonic()
            data = dict(url=url(k, i), observed=now(), http=None)
            try:
                async with sess.get(data["url"], allow_redirects=False) as r:
                    data["http"] = r.status
                    if r.status in [401, 403, 429]:
                        halted = True
                    if r.status != 200:
                        raise ValueError("HTTP " + str(r.status))
                    b = await r.read()
                if any(
                    v in b[:3000] for v in ["安全验证".encode(), "访问验证".encode()]
                ):
                    halted = True
                    raise ValueError("需验证")
                s = b.decode("utf-8-sig")
                m = re.search(r"var config\s*=\s*", s)
                if not m:
                    raise ValueError("配置表不可读")
                d = json.JSONDecoder().raw_decode(s[m.end() :])[0]["result"]
                ids = [str(row["specid"]) for row in d["speclist"]]
                if k == "spec" and i not in ids:
                    raise ValueError("与请求配置不符")
                if k == "series" and str(d["seriesid"]) != i:
                    raise ValueError("与请求车系不符")
                if not ids:
                    raise ValueError("空配置表")
                data["html_sha256"] = hashlib.sha256(b).hexdigest()
                data["ids"] = ids
                (folder / (tag + ".html.gz")).write_bytes(
                    gzip.compress(b, compresslevel=1)
                )
            except Exception as exc:
                data["error"] = str(exc)[:110] or type(exc).__name__
            attempts[tag] += 1
            data["attempt"] = attempts[tag]
            if data.get("error"):
                with (folder / "failures.jsonl").open("a", encoding="utf8") as log:
                    log.write(json.dumps(data, ensure_ascii=False) + "\n")
                if (
                    not halted
                    and attempts[tag] < 2
                    and transient(data["error"], data.get("http"))
                ):
                    await asyncio.sleep(3)
                    todo.append((k, i))
            count[data.get("error", "已取得")] += 1
            data["sha256"] = digest(data)
            save(folder, tag, data)
            done += 1
            if done % 50 == 0 or done < 5 or not todo:
                notify(
                    f"{now()} 已处理 {done}，待处理 {len(todo)}，{count.most_common(6)}"
                )

    async with aiohttp.ClientSession(
        trust_env=True,
        timeout=aiohttp.ClientTimeout(total=40),
        cookie_jar=aiohttp.DummyCookieJar(),
    ) as sess:
        await asyncio.gather(*(run() for _ in range(workers)))
    if halted:
        notify("页面限制访问，停止采集")
