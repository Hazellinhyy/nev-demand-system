# 车市助手的千问微调模型

[GitHub 模型发布页](https://github.com/Hazellinhyy/nev-demand-system/releases/tag/model-qwen2.5-1.5b-v1) · [直接下载 GGUF](https://github.com/Hazellinhyy/nev-demand-system/releases/download/model-qwen2.5-1.5b-v1/student-qwen2.5-1.5b-toolcall-v5-r16-q4_k_m.gguf) · [校验清单](SHA256SUMS) · [基座许可](LICENSE-Qwen.txt)

## 在新电脑上恢复

先按[主项目说明](../README.md#获取完整数据)取得验收分支和 Git LFS 数据，安装 [Ollama](https://ollama.com/download)。安装模型的命令仅使用 Python 3.10 或更新版本的标准库。建议至少留 2.5 GB 空间给下载文件和 Ollama 的模型存储。

在项目根目录执行下列命令。Windows 使用 `py -3` 代替 `python3`。

```sh
python3 start.py install-model
python3 start.py
```

第一条命令只需首次安装时运行。它会启动或复用本机 Ollama，按需从本仓库 Release 下载，核对字节数和 SHA-256，再用 [Modelfile](Modelfile) 导入。看到“模型已就绪，本机推理通过”表示项目专用标签已经实际回答了一次。重复执行会复核已安装的权重和实际推理。第二条命令为日常入口，也可双击启动脚本。

- GitHub 自动生成的源码 ZIP 和 Git 克隆不含 GGUF。准备离线演示时，另存发布页上的 GGUF 到项目 `models/`，保持文件名不变。换机后安装好 Ollama，再运行相同命令，无须访问模型下载站。Python 依赖、浏览器和 Ollama 运行程序也要在断网之前备好。
- 普通桌面启动只自动导入已经放入 `models/` 的文件，不会静默下载大文件。服务仅使用回环地址，复用现有 Ollama 或临时启动服务。退出时只停止启动器自行创建的进程。使用其他部署方式时需独立运行 Ollama。
- 网络中断后重新执行安装命令可尝试续传。校验不符时不导入。同名模型已存在但权重不同会停止安装，请先保留旧模型并解决名称冲突。未安装项目标签时，兼容原本地标签。模型名会显示在助手回答中，显示「系统数据直查」时未使用生成模型。
- 本地问答只向本机的 Ollama 提交问题和候选证据，不需要付费服务密钥。默认桌面入口的销量和充电月报检查另行联网，可以在管理后台调整。

## 文件与来源

| 字段 | 核验值 |
|---|---|
| GGUF | `student-qwen2.5-1.5b-toolcall-v5-r16-q4_k_m.gguf` |
| 本机导入名 | `nev-qwen2.5:1.5b-toolcall-v5-r16` |
| 参数量及量化 | 1,543,714,304，Q4_K_M |
| 文件大小 | 986,048,128 字节 |
| SHA-256 | `da9500953d04f9857ed37012de216f7119d66ee0bb418b51869915d4548a7604` |
| 实测环境 | macOS arm64、Ollama 0.30.11 |

此文件为项目方授权公开的自定义微调版，源自原本机标签 `qwen2.5-1.5b:latest` 的 GGUF 层。元数据标注 `student-qwen2.5`、`toolcall-r16`、`v5`。本次导出保留原始字节，未重新训练或量化。用通用库名称重新拉取的官方模型与该微调文件的摘要不同。此发布仅包含推理权重和恢复资料，未打包个人 Ollama 配置、密钥、训练集或训练流程。

[Qwen2.5-1.5B 基座](https://huggingface.co/Qwen/Qwen2.5-1.5B) 由 Alibaba Cloud 发布，Copyright 2024 Alibaba Cloud，基座采用 Apache License 2.0。微调模型的公开分发由项目方确认。该说明不表示上游对本项目的认可。

安装开发依赖并准备 Chromium 后，运行下面的隔离库测试。它检查五个问答的模型名与数据依据，以及无实绩时的处理。

```sh
.venv/bin/python web/tests/browser_assistant.py --local-model --expect-model nev-qwen2.5:1.5b-toolcall-v5-r16
```
