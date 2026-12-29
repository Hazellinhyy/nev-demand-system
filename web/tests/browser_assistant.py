"""在隔离库验证助手。--local-model 要求本机模型作答，--expect-model 还要求六次模型名一致且符合指定值。"""

import argparse
import json
from pathlib import Path

from browser_vue import account, server
from playwright.sync_api import expect, sync_playwright


def check_evidence(index: int, data: dict) -> None:
    """核对随包快照中的事实，不限定模型选择的解读或追问。"""
    rows = data["rows"]
    assert data["source"] and rows and all(len(row) == len(data["columns"]) for row in rows)
    if index == 0:
        assert [row[:2] for row in rows] == [
            ["2026-08", "29,260"],
            ["2026-09", "50,359"],
            ["2026-10", "7,807"],
        ]
    elif index == 1:
        assert "2026-10" in data["source"]
        assert [row[:3] for row in rows] == [
            ["1", "星愿", "50,190"],
            ["2", "元UP", "28,514"],
            ["3", "零跑A10", "27,247"],
        ]
    elif index == 2:
        assert rows == [
            ["2025-11", "1,932.2", "462.5", "1,469.7"],
            ["2026-11", "2,606.6", "534.1", "2,072.5"],
        ]
        assert data["url"].startswith("https://www.nea.gov.cn/20261222/")
    elif index == 3:
        assert any("销量" in item and "月榜" in coverage for item, coverage in rows)
        assert any(
            "报价" in item
            and "成交价" in coverage
            and any(word in coverage for word in ("非", "不", "无"))
            for item, coverage in rows
        )
        assert any(
            "订单" in item and any(word in coverage for word in ("无", "缺", "未"))
            for item, coverage in rows
        )
    elif index == 4:
        assert data["url"] == "#/analysis?tab=growth&end=2026-10&comparison=yoy"
        assert rows[0] == ["新能源（多种动力）", "324,978", "371,040", "+46,062", "+3.80"]
        assert rows[-1] == ["纯电动", "665,293", "528,888", "-136,405", "-11.27"]
    else:
        assert index == 5 and "MAE" in data["columns"][1]
        assert rows[0][:2] == ["去年同期", "7,216.07"]
        errors = [float(row[1].replace(",", "")) for row in rows]
        assert len(errors) == 5 and errors == sorted(errors)


def run(page, url, password, require_local: bool, expect_model: str | None = None) -> list[dict]:
    page.goto(url + "/")
    page.locator("#dataFreshness").wait_for()
    page.locator("#askMarket").click()
    examples = page.locator("#localAssistant .examples button")
    expect(examples).to_have_count(5)
    records = []

    def question(index: int, expected: str, analyst=False):
        button = examples.nth(index)
        text = button.inner_text()
        path = "/api/forecast/ask" if analyst else "/api/market/ask"
        with page.expect_response(url + path) as query:
            button.click()
        assert query.value.status == 200
        data = query.value.json()
        if require_local or expect_model is not None:
            assert data["model"], data["notice"]
        if expect_model is not None:
            assert data["model"] == expect_model, (text, expect_model, data["model"])
        result = page.locator("#askResult")
        expect(result).to_contain_text(data["answer"])
        expect(result.locator("tbody tr")).to_have_count(len(data["rows"]))
        if data["model"]:
            check_evidence(index, data)
            expect(result.locator(".origin")).to_contain_text(data["model"])
            expect(result.locator("thead th")).to_have_text(data["columns"])
            for i, row in enumerate(data["rows"]):
                expect(result.locator("tbody tr").nth(i).locator("td")).to_have_text(row)
        expect(result).to_contain_text(expected)
        assert page.evaluate("document.body.scrollWidth <= window.innerWidth")
        records.append({"question": text, **data})
        if data["follow_up"]:
            result.locator(".follow").click()
            expect(page.locator("#askInput")).to_have_value(data["follow_up"])

    question(0, "87,426")
    page.set_viewport_size({"width": 390, "height": 844})
    question(1, "星愿")
    question(2, "34.90%")
    question(3, "需求")
    question(4, "3.80")
    page.locator("#askInput").fill("2026-11 Model Y 销量如何？")
    page.locator("#askInput").press("Enter")
    expect(page.locator("#askResult")).to_contain_text("没有 2026-11")
    expect(page.locator("#askResult table")).to_have_count(0)
    page.keyboard.press("Escape")
    page.set_viewport_size({"width": 1440, "height": 900})
    account(page, "assistant_test", password, register=False)
    page.locator("#askMarket").click()
    expect(examples).to_have_count(6)
    question(5, "去年同期", analyst=True)
    assert records[-1]["rows"][0][0] == "去年同期"
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default="chromium", choices=["chrome", "msedge", "chromium"])
    parser.add_argument("--local-model", action="store_true")
    parser.add_argument(
        "--expect-model",
        type=str.strip,
        help="要求六个示例均由指定模型作答，包含 --local-model 检查",
    )
    parser.add_argument("--output", type=Path, help="将示例问答与证据表另存为新的 JSON 文件")
    args = parser.parse_args()
    if args.expect_model == "":
        parser.error("--expect-model 需要完整模型名")
    with server("assistant_test") as (url, password), sync_playwright() as driver:
        browser = driver.chromium.launch(channel=args.channel)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.set_default_timeout(40000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on(
                "request",
                lambda r: errors.append(r.url) if not r.url.startswith(url + "/") else None,
            )
            responses = run(page, url, password, args.local_model, args.expect_model)
            assert not errors, errors
            if args.output:
                with args.output.open("x", encoding="utf-8") as dest:
                    json.dump(responses, dest, ensure_ascii=False, indent=2)
                    dest.write("\n")
            print("PASS 匿名问答、空月、追问、分析员回测、来源表", [r["model"] for r in responses])
        finally:
            browser.close()


if __name__ == "__main__":
    main()
