"""读取真实单车报告的 PDF 和 Excel，检查数值、口径、可编辑图形及字段边界。"""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Barrier

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader
from pypdf.generic import DictionaryObject

from backend.services.forecast_service import get_forecast
from backend.services.single_export import _cjk, excel_bytes, pdf_bytes


@pytest.fixture
def data(isolated_local_db):
    result = get_forecast("Model Y", 12, "新能源汽车", "移动平均")
    return {
        **result,
        "source_note": f"市场数据版本摘要 {result['version_digest']}",
        "selection_note": "按用户指定的算法拟合最近的连续销量。",
        "conclusion": f"本期预计累计销售 {sum(result['forecast_values']):,} 辆。",
        "created_at": "2026-12-26T05:15:00Z",
    }


def test_report_pdf_includes_actual_forecast_and_validation(data):
    pdf = PdfReader(BytesIO(pdf_bytes(data)))
    assert len(pdf.pages) == 1
    page = pdf.pages[0]
    assert float(page.mediabox.width) == pytest.approx(595.28, abs=0.1)
    assert float(page.mediabox.height) == pytest.approx(841.89, abs=0.1)
    content = page.extract_text().replace("\n", "")
    for key in ("vehicle", "model", "version", "maker", "energy_type", "conclusion", "source_note"):
        assert data[key] in content
    for label in ("实际销量", "预测销量", "统计估计", "训练范围", "模型选择", "2026-12-26 13:15"):
        assert label in content
    for label in (data["history_labels"][0], data["history_labels"][-1], *data["forecast_labels"]):
        assert label in content
    for value in data["forecast_values"]:
        assert f"{value:,}" in content
    for metric in ("mae", "rmse", "mape", "smape"):
        assert f"{data['metrics'][metric]:,.3f}" in content
    stream = page.get_contents()
    assert stream is not None and b"[4 2] 0 d" in stream.get_data()


def test_portable_chinese_pdf_on_concurrent_first_use(data):
    font = Path(__file__).resolve().parents[1] / "backend" / "fonts" / "NotoSansSC-Regular.ttf"
    assert (
        sha256(font.read_bytes()).hexdigest()
        == "eeb06b8a64fd04a2744d95579db1571b51027cda61ed78c62e4b730791525461"
    )
    _cjk.cache_clear()
    ready = Barrier(4, timeout=15)

    def export(index):
        label = f"Model Y · 中文版本核验 {index}"
        ready.wait()
        page = PdfReader(BytesIO(pdf_bytes({**data, "vehicle": label}))).pages[0]
        assert label in page.extract_text()
        resources = page["/Resources"]
        assert isinstance(resources, DictionaryObject)
        font_map = resources["/Font"]
        assert isinstance(font_map, DictionaryObject)
        fonts = [ref.get_object() for ref in font_map.values()]
        cjk = [font for font in fonts if "NotoSansSC" in str(font.get("/BaseFont"))]
        assert cjk and all("/ToUnicode" in font for font in cjk)
        assert all(font["/FontDescriptor"]["/FontFile2"].get_data() for font in cjk)

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(export, range(4)))
    assert _cjk.cache_info().misses == 1


def test_excel_monthly_data_and_editable_chart(data):
    book = load_workbook(BytesIO(excel_bytes(data)))
    assert book.sheetnames == ["预测报告", "月度销量", "验证指标"]
    report, monthly, metrics = book.worksheets
    rows = list(monthly.values)
    assert rows[0] == ("月份", "实际销量（辆）", "预测销量（辆）", "性质")
    past = list(zip(data["history_labels"], data["history_values"]))
    future = list(zip(data["forecast_labels"], data["forecast_values"]))
    assert rows[1:] == [(m, v, None, "历史实绩") for m, v in past] + [
        (m, None, v, "预测值（统计估计）") for m, v in future
    ]
    assert monthly.auto_filter.ref == f"A1:D{len(rows)}"
    assert [c.value for c in metrics[2]] == [
        data["metrics"][k] for k in ("mae", "rmse", "mape", "smape")
    ]
    assert metrics["C2"].number_format == '0.000"%"'
    charts = getattr(report, "_charts", ())
    assert len(charts) == 1
    chart = charts[0]
    assert chart.display_blanks == "gap"
    assert len(chart.series) == 2
    for series, column, dash, points, offset in (
        (chart.series[0], "B", "solid", past, 0),
        (chart.series[1], "C", "dash", future, len(past)),
    ):
        assert series.val.numRef.f == f"'月度销量'!${column}$2:${column}${len(rows)}"
        assert series.graphicalProperties.line.prstDash == dash
        assert [v.v for v in series.cat.strRef.strCache.pt] == [row[0] for row in rows[1:]]
        assert [(v.idx, v.v) for v in series.val.numRef.numCache.pt] == [
            (i + offset, v) for i, (_, v) in enumerate(points)
        ]


def test_missing_validation_and_single_month_marker(data):
    single = {
        **data,
        "metrics": None,
        "forecast_labels": data["forecast_labels"][:1],
        "forecast_values": data["forecast_values"][:1],
        "conclusion": "单月需求估计，仅供参考。",
    }
    report, monthly, metrics = load_workbook(BytesIO(excel_bytes(single))).worksheets
    assert all(c.value is None for c in metrics[2])
    assert "没有可用" in metrics["A3"].value
    assert monthly.max_row == len(data["history_labels"]) + 2
    charts = getattr(report, "_charts", ())
    assert len(charts) == 1 and charts[0].series[1].marker.symbol == "circle"
    text = PdfReader(BytesIO(pdf_bytes(single))).pages[0].extract_text()
    assert "没有可用" in text
    assert single["forecast_labels"][0] in text


def test_export_never_interprets_text_as_formula_or_serializes_private_payload(data):
    params = {
        **data,
        "vehicle": "=1+2",
        "source_note": r"来源 /Users/other/not_allowed 和 C:\files\not_allowed。",
        "selection_note": "Bearer not_allowed token=not_allowed",
        "published_snapshots": {"source": "not_allowed"},
        "basis_rows": [{"secret": "not_allowed"}],
        "observations": [{"secret": "not_allowed"}],
    }
    pdf = PdfReader(BytesIO(pdf_bytes(params)))
    assert "not_allowed" not in "".join(page.extract_text() for page in pdf.pages)
    book = load_workbook(BytesIO(excel_bytes(params)))
    title = book.worksheets[0]["A1"].value
    assert isinstance(title, str) and title.startswith("=1+2")
    for ws in book:
        for row in ws:
            for cell in row:
                assert cell.data_type != "f"
                assert "not_allowed" not in str(cell.value)
