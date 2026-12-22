"""在独立浏览器上下文回放已采集的公开配置页，按单元格读取页面显示的文字。"""

import gzip
import hashlib
import re
from contextlib import contextmanager
from html import unescape

from lxml import html as markup
from playwright.sync_api import sync_playwright

from .full_catalog import read, save
from .oweidata import digest, launch
from .year_capture import url

JS = r"""() => {
 const box=document.createElement('section');
 box.id='auditcells';
 const strings=[], codes=new Map();
 function code(v){
    if (typeof v!=='string' || !v.includes('<span'))return v;
    if(!codes.has(v)){
        const line=document.createElement('p'), k=strings.length;
        line.append('§'+k+'§');
        let t=document.createElement('template');t.innerHTML=v;
        for(let child of t.content.childNodes){
            if(child.nodeType===3)line.append(child.textContent);
            else if(child.tagName==='SPAN') {
                let el=document.createElement('span');
                el.className=child.className;el.textContent=child.textContent;line.append(el);
            }else line.append(child.textContent||'');
        }
        line.append('§END§');box.append(line);codes.set(v,k);strings.push(v);
    }
    return {cell:codes.get(v)};
 }
 const cfg=window.config?.result, rows=[];
 if(!cfg?.speclist?.length)throw Error('无可读的配置表');
 const ids=cfg.speclist.map(i=>String(i.specid));
 function add(item){
    const cells=new Map(item.valueitems.map(v=>[String(v.specid),v.value]));
    rows.push([code(item.name),...ids.map(id=>code(cells.get(id)??''))])
 }
 for(let group of cfg.paramtypeitems)for(let item of group.paramitems)add(item);
 for(let group of window.option?.result?.configtypeitems||[])for(let item of group.configitems)add(item);
 for(const [label,source] of [['外观颜色',window.color],['内饰颜色',window.innerColor]]){
    const byid=new Map((source?.result?.specitems||[]).map(v=>[String(v.specid),v.coloritems]));
    if (byid.size)rows.push([label,...ids.map(id=>(byid.get(id)||[]).map(v=>v.name+(Number(v.price)>0?' ￥'+v.price:'')).join(' '))])
 }
 const bags=new Map();
 for(let section of window.bag?.result?.bagtypeitems||[]){
    for(let obj of section.bagitems||[])for(let v of obj.valueitems||[]){
        if(!v.name)continue;
        if(!bags.has(v.name))bags.set(v.name,new Map());
        bags.get(v.name).set(String(obj.specid),v.description||'');
    }
 }
 for(let [k,set]of bags)rows.push([code(k),...ids.map(id=>code(set.get(id)||''))]);
 document.body.append(box);
 return {ids,rows,count:strings.length,title:document.title}
}"""


def textcell(v, lookup):
    if isinstance(v, dict):
        return lookup[v["cell"]].strip()
    return re.sub(
        r"\s+", " ", unescape(re.sub("<[^>]*>", "", str(v))).replace("\xa0", " ")
    ).strip()


@contextmanager
def renderer():
    with sync_playwright() as p:
        b = launch(p)
        c = b.new_context(
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            service_workers="block",
            accept_downloads=False,
        )
        try:
            tab = c.new_page()
            cache = {}

            def local(r):
                if r.request.resource_type == "document" and r.request.url == cache.get(
                    "url"
                ):
                    r.fulfill(
                        status=200,
                        body=cache["body"],
                        content_type="text/html; charset=utf-8",
                    )
                else:
                    r.abort()

            c.route("**/*", local)

            def render(body, source):
                if not re.fullmatch(
                    r"https://car\.autohome\.com\.cn/config/(spec|series)/\d+\.html",
                    source,
                ):
                    raise ValueError("无效来源")
                # 离线只保留车型数据及页面本身提供的显示样式，禁止远程资源。
                root = markup.fromstring(body.decode("utf-8-sig"))
                scripts = root.xpath("//script[not(@src)]/text()")
                index = next(i for i, t in enumerate(scripts) if "var config =" in t)
                visible = [scripts[index]] + [
                    j
                    for j in scripts[index + 1 :]
                    if j.lstrip().startswith("(function(") and len(j) > 7000
                ]
                minimal = (
                    """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'"></head><body>"""
                    + "".join("<script>" + t + "</script>" for t in visible)
                    + "</body></html>"
                )
                cache.update(url=source, body=minimal.encode())
                tab.goto(source, wait_until="domcontentloaded", timeout=12500)
                d = tab.evaluate(JS)
                text = tab.locator("#auditcells").aria_snapshot(timeout=3500)
                lookup = {int(i): v for i, v in re.findall(r"§(\d+)§(.*?)§END§", text)}
                if len(lookup) != d["count"]:
                    raise ValueError(f"可读单元格 {len(lookup)} / {d['count']}")
                d["rows"] = [[textcell(x, lookup) for x in row] for row in d["rows"]]
                if (
                    d["rows"][0][0] != "车型名称"
                    or d["rows"][1][0] != "厂商指导价(元)"
                    or not {"级别", "能源类型", "厂商"} <= {r[0] for r in d["rows"]}
                ):
                    raise ValueError(
                        "渲染后字段不完整 " + str([r[0] for r in d["rows"][:6]])
                    )
                return d

            yield render
        finally:
            b.close()


def replay(src, dest, render):
    d = read(src)
    if "error" in d:
        return "下载失败"
    stem = src.name.split(".")[0]
    if url(*stem.split("_")) != d["url"]:
        raise ValueError("地址与编号不符")
    b = gzip.decompress((src.parent / (stem + ".html.gz")).read_bytes())
    if hashlib.sha256(b).hexdigest() != d["html_sha256"]:
        raise ValueError("文件摘要异常")
    data = render(b, d["url"])
    if data["ids"] != d["ids"]:
        raise ValueError("配置编号不符")
    result = {**d, **data}
    result.pop("sha256", None)
    result["sha256"] = digest(result)
    save(dest, stem, result)
    return "已解析"
