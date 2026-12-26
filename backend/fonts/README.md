# 报告中文字体

单车报告使用随包提供的简体中文 Noto Sans SC。运行时不联网。ReportLab 只向每份 PDF 嵌入实际用到的字形，保留 Unicode 映射供搜索和复制。生成字体的工具不属于系统运行依赖。

原件来自 [Google Fonts 固定提交](https://github.com/google/fonts/tree/a85815a42757630ce188fdad368c2dfc444d4773/ofl/notosanssc)。本目录提供由该原件生成的常规字重静态实例及 [SIL Open Font License 1.1](OFL.txt)。许可正文只移除一行行尾空格。保留该文件与版权说明一同分发。

| 文件 | SHA256 |
|---|---|
| [原始可变字体](https://raw.githubusercontent.com/google/fonts/a85815a42757630ce188fdad368c2dfc444d4773/ofl/notosanssc/NotoSansSC%5Bwght%5D.ttf) | `a3041811a78c361b1de50f953c805e0244951c21c5bd412f7232ef0d899af0da` |
| [静态字重 400](NotoSansSC-Regular.ttf) | `eeb06b8a64fd04a2744d95579db1571b51027cda61ed78c62e4b730791525461` |

## 重建方式

在临时工作目录以 Python 3.12、fonttools 4.61.1 将原件保存为 `noto-vf.ttf` 后执行以下脚本。保留原文件时间字段，避免本机生成时间改变摘要。

```python
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

font = TTFont("noto-vf.ttf", recalcTimestamp=False)
static = instantiateVariableFont(font, {"wght": 400}, updateFontNames=True)
static.save("NotoSansSC-Regular.ttf")
```

仓库根目录执行 `python -m pytest -q tests/test_single_export.py`，检查静态字体摘要和并发导出后的嵌入字体、中文文本与预测数字。
