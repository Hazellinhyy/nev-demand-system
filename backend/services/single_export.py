"""从已授权、已计算的单车预测渲染报告。不加载市场快照，也不重新拟合模型。"""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.chart.axis import NumericAxis, Scaling, TextAxis
from openpyxl.chart.data_source import AxDataSource, NumData, NumVal, StrData, StrRef, StrVal
from openpyxl.chart.legend import Legend
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFError, TTFont
from reportlab.platypus import Flowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table

from ..core.singleflight import singleflight

_INK, _MUTED, _LINE = "15343C", "536E76", "DAE6E8"
_TEAL, _LIGHT = "006F66", "EAF6F3"
_AMBER, _CREAM = "B05612", "FFF4E9"
_METRICS = (("MAE", "辆"), ("RMSE", "辆"), ("MAPE", "%"), ("sMAPE", "%"))
_LIMITS = "销量是需求的近似观测值。预测为统计估计，不是实际销量。模型未提供可靠预测区间。"
_PRIVATE = re.compile(
    r"(?:\b(?:password|token|secret|api[_-]?key)\s*[:=]\s*|\bbearer\s+"
    r"|(?:\b[a-z]:[\\/]|\\\\|(?:^|(?<=[\s:：=（(]))/(?!/)))[^，。；,;）)\s]+",
    re.IGNORECASE,
)


def _text(value: object) -> str:
    """仅对公开字段做文本输出，去除控制字符、路径和明显的凭据。"""
    text = "".join(c if c.isprintable() else " " for c in str(value or ""))
    return _PRIVATE.sub("［已隐藏］", text).strip()


def _created(data: dict) -> str:
    value = datetime.fromisoformat(data["created_at"].replace("Z", "+00:00"))
    if value.tzinfo:
        value = value.astimezone(timezone(timedelta(hours=8)))
        return value.strftime("%Y-%m-%d %H:%M") + "（北京时间）"
    return value.strftime("%Y-%m-%d %H:%M")


def _metrics(data: dict) -> tuple[list[float | None], str]:
    metrics = data.get("metrics") or {}
    values = [metrics.get(label.lower()) for label, _ in _METRICS]
    if not metrics:
        return values, "本次没有可用的留出验证指标，空缺项不表示误差为零。"
    n = metrics["test_months"]
    labels = data["history_labels"]
    note = (
        f"验证模型为 {_text(metrics['validation_model'])}。留出 {labels[-n]} 至 {labels[-1]} "
        f"共 {n} 个月验证，其余 {len(labels) - n} 个月训练。MAPE 排除实绩为零的月份。"
    )
    if metrics["validation_model"] != data["model"]:
        note += "验证模型与最终模型不同，误差仅反映验证模型的表现。"
    return values, note


def _version(data: dict) -> str:
    label = _text(data["version"])
    digest = data.get("version_digest")
    if digest and re.fullmatch("[a-f0-9]{64}", digest):
        return f"{label} · {digest[:12]}"
    return label


def _summary(data: dict) -> list[tuple[str, str]]:
    labels, future = data["history_labels"], data["forecast_labels"]
    return [
        ("数据来源", _text(data["source_note"])),
        ("训练范围", f"{labels[0]} 至 {labels[-1]}，连续 {len(labels)} 个月"),
        ("预测范围", f"{future[0]} 至 {future[-1]}，共 {len(future)} 个月"),
        ("预测模型", _text(data["model"])),
        ("模型选择", _text(data["selection_note"])),
        ("分析结论", _text(data["conclusion"])),
        ("使用限制", _text(data["date_note"]) + _LIMITS),
    ]


@singleflight
@lru_cache(maxsize=1)
def _cjk() -> str:
    # 优先嵌入可用的开源 TrueType 字体，标准简体中文 CID 字体用于无字体的离线安装。
    for path in (
        Path(__file__).resolve().parents[1] / "fonts" / "NotoSansSC-Regular.ttf",
        Path("/usr/share/fonts/truetype/noto/NotoSansSC-Regular.ttf"),
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
        Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
    ):
        if path.is_file():
            try:
                pdfmetrics.registerFont(TTFont("NEV-CJK", str(path)))
                return "NEV-CJK"
            except (OSError, TTFError):
                continue
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"


def _color(value: str):
    return HexColor("#" + value)


class _Trend(Flowable):
    """实线仅绘制历史值。预测虚线以最后一个观测点为连接点。"""

    def __init__(self, data: dict, width: float):
        super().__init__()
        self.width, self.height = width, 179
        self.data = data

    def draw(self):
        c = self.canv
        values = self.data["history_values"] + self.data["forecast_values"]
        labels = self.data["history_labels"] + self.data["forecast_labels"]
        boundary = len(self.data["history_values"]) - 1
        step = max(1, max(values) / 4)
        base = 10 ** math.floor(math.log10(step))
        step = base * next(x for x in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10) if x * base >= step)
        left, right = 49, self.width - 18
        bottom, top = 23, self.height - 29

        def x(i):
            return left + (right - left) * i / (len(values) - 1)

        def y(v):
            return bottom + (top - bottom) * v / (4 * step)

        c.setFillColor(_color(_CREAM))
        c.rect(x(boundary), bottom, right - x(boundary), top - bottom, fill=1, stroke=0)
        c.setStrokeColor(_color(_LINE))
        c.setFillColor(_color(_MUTED))
        c.setFont("Helvetica", 8)
        c.setLineWidth(0.6)
        for j in range(5):
            tick = j * step
            c.line(left, y(tick), right, y(tick))
            c.drawRightString(left - 7, y(tick) - 3, f"{tick:,g}")
        ticks = [0, len(values) - 1]
        for i in (boundary, *(round((len(values) - 1) * j / 5) for j in range(1, 5))):
            if all(abs(x(i) - x(k)) > 43 for k in ticks):
                ticks.append(i)
        for i in sorted(ticks):
            c.drawCentredString(x(i), 7, labels[i])
        c.setLineJoin(1)  # 急剧变化月份的折点不能出现越过实际取值的尖角。
        for label, color, start, end, offset in (
            ("实际销量", _TEAL, 0, boundary, 0),
            ("预测销量", _AMBER, boundary, len(values) - 1, 86),
        ):
            c.setStrokeColor(_color(color))
            c.setFillColor(_color(color))
            c.setLineWidth(1.6)
            if start:
                c.setDash(4, 2)
            c.line(left + offset, top + 18, left + offset + 20, top + 18)
            c.setFont(_cjk(), 9)
            c.drawString(left + offset + 26, top + 15, label)
            path = c.beginPath()
            path.moveTo(x(start), y(values[start]))
            for i in range(start + 1, end + 1):
                path.lineTo(x(i), y(values[i]))
            c.drawPath(path)
            c.setDash()
            c.circle(x(end), y(values[end]), 2.4, stroke=0, fill=1)


def pdf_bytes(data: dict) -> bytes:
    """输出中文 A4 矢量报告。动态文字按可用宽度换行，长说明自动分页。"""
    stream = BytesIO()
    font = _cjk()
    doc = SimpleDocTemplate(
        stream,
        pagesize=A4,
        leftMargin=31,
        rightMargin=31,
        topMargin=49,
        bottomMargin=44,
        title="单车销量预测分析报告",
        author="NEV Demand System",
    )
    width = doc.width - 12

    def frame(c, _):
        c.setFont("Helvetica-Bold", 10)
        c.setFillColor(_color(_TEAL))
        c.drawString(37, A4[1] - 32, "NEV  /  DEMAND")
        c.setFont(font, 9)
        c.drawRightString(A4[0] - 37, A4[1] - 32, "单车销量预测分析报告")
        c.setStrokeColor(_color(_LINE))
        c.line(37, 38, A4[0] - 37, 38)
        c.line(37, A4[1] - 42, A4[0] - 37, A4[1] - 42)
        c.setFillColor(_color(_MUTED))
        c.drawString(37, 23, "生成时间  " + _created(data))
        c.drawRightString(A4[0] - 37, 23, f"第 {c.getPageNumber()} 页")

    def text(value: str, size=10, color=_INK, gap=4):
        style = ParagraphStyle(
            "report",
            fontName=font,
            textColor=_color(color),
            fontSize=size,
            leading=size * 1.45,
            spaceAfter=gap,
            wordWrap="CJK",
        )
        return Paragraph(escape(_text(value)), style)

    def table(rows, cols, accent):
        commands = [
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("FONT", (0, 0), (-1, -1), font, 9),
            ("TEXTCOLOR", (0, 0), (-1, -1), _color(_MUTED)),
            ("ROWBACKGROUNDS", (0, 0), (-1, -1), [_color("F2F6F7"), _color("FFFFFF")]),
            ("LINEBELOW", (0, -1), (-1, -1), 0.5, _color(_LINE)),
        ]
        for i in range(1, len(rows), 2):
            commands.extend(
                [
                    ("FONT", (0, i), (-1, i), "Helvetica-Bold", 11),
                    ("TEXTCOLOR", (0, i), (-1, i), _color(accent)),
                ]
            )
        return Table(rows, colWidths=[width / cols] * cols, rowHeights=20, style=commands)

    meta = "   /   ".join((_text(data["maker"]), _text(data["energy_type"]), _version(data)))
    summary = dict(_summary(data))
    story = [
        text(data["vehicle"] + "  销量预测", 21),
        text(meta, 10, _MUTED, 10),
        text("分析结论", 13, _TEAL),
        text(summary["分析结论"], 11),
        text("历史走势与预测（辆）", 13, _TEAL),
        _Trend(data, width),
    ]
    months, estimates = data["forecast_labels"], data["forecast_values"]
    cols = min(len(months), 6)
    rows = []
    for i in range(0, len(months), cols):
        rows.extend((months[i : i + cols], [f"{v:,}" for v in estimates[i : i + cols]]))
    values, validation = _metrics(data)
    story.extend(
        [
            KeepTogether(
                [
                    text("逐月预测销量（辆）    " + summary["预测范围"], 11, _TEAL),
                    table(rows, cols, _AMBER),
                ]
            ),
            Spacer(1, 10),
            KeepTogether(
                [
                    text("留出验证误差", 13, _TEAL),
                    table(
                        [
                            [f"{m} ({u})" for m, u in _METRICS],
                            ["-" if v is None else f"{v:,.3f}" for v in values],
                        ],
                        4,
                        _TEAL,
                    ),
                    Spacer(1, 5),
                    text(validation, 9, _MUTED),
                ]
            ),
            Spacer(1, 5),
            KeepTogether(
                [text("模型与数据依据", 13, _TEAL), text("预测模型   " + summary["预测模型"])]
            ),
            *[
                text(k + "   " + summary[k])
                for k in ("训练范围", "模型选择", "数据来源", "使用限制")
            ],
        ]
    )
    doc.build(story, onFirstPage=frame, onLaterPages=frame)
    return stream.getvalue()


def _monthly_chart(ws, labels: list[str], columns: list[list[int | None]]) -> LineChart:
    """引用月度原始单元格，同时给只读预览器保留缓存。缺失段不能补成零。"""
    count = len(labels)
    chart = LineChart()
    chart.width, chart.height = 20, 10
    chart.title = "历史走势与预测"
    chart.legend = Legend(legendPos="b")
    chart.y_axis = NumericAxis(title="销量（辆）", scaling=Scaling(min=0), numFmt="#,##0")
    spacing = max(1, math.ceil(count / 7))
    chart.x_axis = TextAxis(tickLblSkip=spacing, tickMarkSkip=spacing)
    chart.display_blanks = "gap"
    chart.add_data(
        Reference(ws, min_col=2, max_col=3, min_row=1, max_row=count + 1), titles_from_data=True
    )
    categories = StrRef(
        f=str(Reference(ws, min_col=1, min_row=2, max_row=count + 1)),
        strCache=StrData(ptCount=count, pt=[StrVal(idx=i, v=m) for i, m in enumerate(labels)]),
    )
    for i, (series, values) in enumerate(zip(chart.series, columns)):
        series.cat = AxDataSource(strRef=categories)
        series.tx.strRef.strCache = StrData(
            ptCount=1, pt=[StrVal(idx=0, v=ws.cell(1, i + 2).value)]
        )
        series.val.numRef.numCache = NumData(
            formatCode="#,##0",
            ptCount=count,
            pt=[NumVal(idx=j, v=v) for j, v in enumerate(values) if v is not None],
        )
        series.smooth = False
        line = series.graphicalProperties.line
        line.width = 25000
        line.solidFill = _AMBER if i else _TEAL
        line.prstDash = "dash" if i else "solid"
        if i:
            # 一个月的外推没有线段。单独保留圆点以显示该月的预测。
            series.marker.symbol = "circle"
            series.marker.size = 5
            series.marker.graphicalProperties.solidFill = _AMBER
            series.marker.graphicalProperties.line.solidFill = _AMBER
    return chart


def _cell(ws, row, col, value, *, color=_INK, fill=None, size=11, bold=False):
    cell = ws.cell(row, col)
    if isinstance(value, str):
        # 明确写入字符串类型，保证 = 等开头的车名、厂商和说明不会成为公式。
        cell.value = _text(value)
        cell.data_type = "s"
    else:
        cell.value = value
    cell.font = Font(size=size, bold=bold, color=color)
    if fill:
        cell.fill = PatternFill("solid", fgColor=fill)
    cell.alignment = Alignment(vertical="center", wrap_text=True, indent=1)
    return cell


def _sheet(ws, widths, headers=None):
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    for i, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    if headers:
        ws.freeze_panes = "A2"
        ws.print_title_rows = "1:1"
        ws.row_dimensions[1].height = 28
        for i, label in enumerate(headers, 1):
            _cell(ws, 1, i, label, color="FFFFFF", fill=_TEAL, bold=True)


def _height(value: str, chars: int) -> int:
    # Excel 不为合并单元格自动行高，给中文、数字及西文混排设置近似高度。
    units = sum(1 if char.isascii() else 2 for char in value)
    return min(400, 10 + 19 * max(1, math.ceil(units / chars)))


def excel_bytes(data: dict) -> bytes:
    """可编辑的原生折线图与逐月数据。只导出本次预测涉及的字段。"""
    book = Workbook()
    report = book.worksheets[0]
    report.title = "预测报告"
    monthly = book.create_sheet("月度销量")
    validation = book.create_sheet("验证指标")
    _sheet(monthly, [18, 23, 23, 30], ["月份", "实际销量（辆）", "预测销量（辆）", "性质"])
    labels = data["history_labels"] + data["forecast_labels"]
    actual, estimates = data["history_values"], data["forecast_values"]
    columns = [actual + [None] * len(estimates), [None] * len(actual) + estimates]
    for i, label in enumerate(labels):
        row = i + 2
        is_future = i >= len(actual)
        fill = _CREAM if is_future else _LIGHT if i % 2 == 0 else None
        color = _AMBER if is_future else _TEAL
        values = (
            label,
            columns[0][i],
            columns[1][i],
            "预测值（统计估计）" if is_future else "历史实绩",
        )
        monthly.row_dimensions[row].height = 21
        for col, value in enumerate(values, 1):
            cell = _cell(monthly, row, col, value, fill=fill, color=color)
            if col in (2, 3):
                cell.number_format = "#,##0"
    monthly.auto_filter.ref = monthly.dimensions

    _sheet(validation, [22] * 4, [f"{label} ({unit})" for label, unit in _METRICS])
    metrics, note = _metrics(data)
    validation.row_dimensions[2].height = 32
    for i, value in enumerate(metrics, 1):
        cell = _cell(validation, 2, i, value, color=_TEAL, fill=_LIGHT, bold=True)
        cell.number_format = "#,##0.000" if i < 3 else '0.000"%"'
    validation.merge_cells("A3:D3")
    _cell(validation, 3, 1, note, color=_MUTED)
    validation.row_dimensions[3].height = _height(note, 74)

    _sheet(report, [18] + [16] * 6)
    report.page_setup.fitToHeight = 1
    report.merge_cells("A1:G1")
    report.row_dimensions[1].height = 38
    _cell(
        report,
        1,
        1,
        f"{data['vehicle']}  单车销量预测分析报告",
        fill=_TEAL,
        color="FFFFFF",
        size=15,
        bold=True,
    )
    items = [
        ("厂商与能源", "   /   ".join(_text(data[k]) for k in ("maker", "energy_type"))),
        ("数据版本", _version(data)),
        ("生成时间", _created(data)),
        *_summary(data),
        ("留出验证", note + "详见「验证指标」工作表。"),
    ]
    for row, (label, value) in enumerate(items, 2):
        report.row_dimensions[row].height = _height(value, 83)
        _cell(report, row, 1, label, fill=_LIGHT, color=_TEAL, bold=True)
        report.merge_cells(start_row=row, end_row=row, start_column=2, end_column=7)
        _cell(report, row, 2, value, fill="F5F9FA" if row % 2 else None)
    report.add_chart(_monthly_chart(monthly, labels, columns), f"A{len(items) + 3}")
    report.print_area = f"A1:G{len(items) + 23}"
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()
