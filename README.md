# 新能源汽车市场需求预测系统

**直接打开**　macOS 双击 `run_mac.command`，Windows 双击 `run_windows.bat`。系统自动打开[新能源车市首页](http://127.0.0.1:8003/)。点击「体验预测」即可使用分析员功能，无需填写账号。再次双击会打开已运行的演示，当前报告保留至停服。

**车市 AI 助手**　首页可直接询问车型销量、市场排行和充电设施，分析员还能查询滚动回测。优先使用项目专用的千问 1.5B 微调版，未连接本机模型时显示数据直查。默认桌面入口启动后按计划检查月榜与能源局月报，点击「时效详情」核对月份。见[问答、数据更新和多因素对照实验](docs/多因素检验与数据更新.md)。

**四类外部因素回测**　点击「体验预测」，选择新能源汽车、Model Y 和 3 个月，打开「多因素检验」。在「四项共同窗口」比较政策、充电设施、价格和消费者关注度，点击每行核对实绩与预测。展开全样本对照可查看同期 92 个车系的表现。见[系统设计、数据口径、实测结果与复现](docs/四类外部因素设计与回测.md)。

**增长拆解**　在[市场分析](http://127.0.0.1:8003/web/#/analysis?tab=growth&comparison=mom)查看各动力类型的销量增减、份额变化及增长贡献。切换「同车系」可排除入榜、退榜和动力标签变动的影响，再导出明细。见[插混车系对照与计算方法](docs/多因素检验与数据更新.md#动力类型与销量增长拆解)。

以车系月销量近似市场需求，结合汽车之家配置按月识别动力类型。系统提供市场分析、销量预测与多模型对比、四车滚动回测、电池需求情景、数据核验及实验报告。FastAPI 与 SQLite 单机运行，随包提供 Vue 3 构建，日常使用无需 Node.js。

[质量目标与持续验收](docs/质量目标与持续验收.md) · [车群预测实验与验收](docs/车群季节修正与复核.md) · [架构复审与性能验收](docs/架构复审与性能验收.md) · [工程复审与回归](docs/系统工程复审与回归.md) · [整改报告与三平台验收](docs/毕业设计整改与三平台验收.md) · [原评审记录](docs/毕业设计评审与专项复核.md) · [需求与系统设计](docs/毕业设计需求与系统设计.md) · [答辩演示流程](docs/答辩演示流程.md)

分析员和管理员可以在「模型评估 → 九期滚动检验」逐期比较五种方法，或在「多车外部检验」复核原八模型规则。在「报告中心」打开单车报告，选择「实绩复核版本」并点击「核对后续实绩」，可直接对照两版的后到销量。离线交付请保留完整的 `docs/验收样例/` 目录。

在「模型评估与比较 → 车群季节修正」查看逐期结果和剔除不同起点后的变化。这个可选实验仅用于新能源汽车三个月预测。九期合并平均绝对误差较固定加权低 2.92%，剔除两个 11 月起点后反而高 4.12%。保留原推荐规则。十月起点的 188 个车系只有封存预测，后到实绩未齐。

## 毕设答辩一键演示

取得[完整项目和数据](#获取完整数据)后，在项目根目录执行一条命令。首次安装依赖需要联网，建议答辩前先启动一次。使用 Python 3.11 或 3.12。

| 系统 | 启动命令 |
|---|---|
| macOS、Linux | `python3 start.py` |
| Windows | `py -3 start.py` |

打开首页即可查看销量、车型和数据质量。选好车型点击「体验预测」进入需求预测。切换身份时，退出当前账号后点击右上角「登录」，选择所需角色。点击需要权限的页面也会弹出登录框，登录成功后继续访问原目标。

<details>
<summary>需要手动输入时查看公开演示账号</summary>


| 演示角色 | 用户名 | 密码 | 可演示的操作 |
|---|---|---|---|
| 市场分析员 | `demo_analyst` | `NEV@Analyst26` | 车型分析、预测、模型比较、库存试算和导出 |
| 系统管理员 | `demo_admin` | `NEV@Admin26` | 发布报告、用户权限、操作审计和数据管理 |
| 普通用户 | `demo_viewer` | `NEV@Viewer26` | 浏览市场和已发布报告，无法进入管理后台 |

</details>

**三分钟演示路线**

1. 分析员进入「需求预测」，选择 Model Y、3 个月和移动平均，生成单车报告，记下报告编号。
2. 退出登录，换管理员。在「报告中心」找到报告，点「详情 → 发布报告」并确认。在「管理后台 → 用户与审计 → 操作审计」核对发布记录。
3. 换普通用户，在「报告中心」打开刚发布的报告。三次登录用同一个运行中的服务，中间不要停服。

**仅用于本机答辩。** 账号和密码是公开演示样例，销量和实验仍使用随包真实数据与计算结果。请勿输入真实业务资料、转发端口或复用这些密码。快捷登录仅在独立的临时库中提供。正常停服自动清理本次账号变更、上传和报告，重启恢复初始三账号。需留存的 PDF 或 Excel 请提前导出。

保留启动终端，演示结束按 Ctrl+C。也可在另一个终端运行 `python3 start.py stop`，Windows 将 `python3` 换成 `py -3`。需要跨次保存实验请使用[持久演示库](#安装与启动)。

## 获取完整数据

安装 Git 和 Git LFS。以下命令取得本轮验收分支。已有仓库可用 `git branch --show-current` 核对分支后，在项目根目录执行最后两条。

```sh
git lfs install
git clone --branch verification/nev-graduation-20261226 https://github.com/Hazellinhyy/nev-demand-system.git
cd nev-demand-system
git lfs pull
git lfs fsck
```

确认 `evidence/full/历史存档_教师列.csv` 为 106,287,480 字节。若拿到的是几十到几百字节的 LFS 指针，先补全实体再做参数核验。使用完整离线包时保留各目录的相对位置，参见[快速使用说明](START_HERE_CN.txt)。

## 新电脑安装本机 AI 助手

原微调版按原始 GGUF 字节保存在[本仓库的模型发布页](https://github.com/Hazellinhyy/nev-demand-system/releases/tag/model-qwen2.5-1.5b-v1)，约 986 MB，单独下载。安装 [Ollama](https://ollama.com/download) 后在项目根目录执行一次 `python3 start.py install-model`，Windows 执行 `py -3 start.py install-model`。启动器会校验文件并做一次本机推理。日常使用仍双击启动脚本。见[离线恢复、模型来源和验收方法](models/README.md)。

## 安装与启动

以下为需要跨次保留账号、报告和上传资料时的运维说明。默认桌面入口使用独立临时库。已有长期账号继续在对应的原库使用，无需重建或迁移。

推荐 64 位 Python 3.11 或 3.12。以下命令从项目根目录运行，Windows 可用 `py -3` 代替 `python3`。首次联网安装依赖，启动器会管理项目内的 `.venv`。演示环境默认单独存储于 `data/runtime/demo/`。只浏览公开市场数据时可以跳过 `init-admin`。

```sh
python3 start.py install
python3 start.py check --profile demo
python3 start.py init-admin --profile demo
python3 start.py --profile demo
```

请在服务停止时从本机终端执行 `init-admin`。核对环境和数据库路径，再输入新用户名和两次密码。已有启用管理员时命令会退出，原账号和实验归属保持不变。日常库使用 `--profile local`，启动和管理时须选择同一环境。

- 游客打开[演示首页](http://127.0.0.1:8002/)或 [Vue 入口](http://127.0.0.1:8002/web/)即可进入「市场总览」。首次访问默认选择「最新发布版本」和「新能源汽车」。点击页面标题旁的截止月可查「基准数据集」。数据截止月取自所选版本，缺少在线更新时间时显示「暂无在线记录」。
- 在「市场洞察」按时间范围、能源类型、厂商和车型查看样本销量、能源结构与排行。点车型名称进入车型详情查看月度走势，点「完整排行」可搜索、排序、分页和导出 CSV。同名车系按名称汇总趋势，排行按厂商、能源类型和编号分列。榜内检索保留区间名次和份额分母，末月缺测不填零。无法唯一识别的车系不能直接预测。
- 「数据管理与报告」中的「数据质量」向游客开放汇总。全版能源识别覆盖率独立于市场筛选，点「查看未分类原因」可查看原因和受影响月份。分析员和管理员还能查看明细，展开「能源补证试算」比较[同厂与别名假设](docs/能源补证与覆盖试算.md)，导出逐月影响和记录依据。试算不改变正式版本。
- 分析员和管理员从「预测与研究」进入「需求预测」「模型评估与比较」或「专题研究」。可先查看历史销量，再选周期和算法执行预测，也可把比较页中测试期 RMSE 最低的合格模型带入单车预测。比较和专题研究实验保存后，可在「报告中心」按编号导出和重跑。
- 管理员通过顶栏「管理后台」查看「数据版本」「数据治理」「历史核验」和「数据资产」。治理记录按批次列出范围、核验依据和处理结果。「数据采集任务」提供快照、采集与更新计划。「分析前台」可返回市场总览。两个工作区共用一个 Vue 应用。
- 公开注册一律获得普通用户权限，可阅读已发布报告。管理员在「管理后台 → 用户与审计 → 用户管理」创建账号、分配角色、停用或启用账号，在「操作审计」按操作者和目标账号查记录。管理员创建的账号须先修改初始密码，再重新登录。
- 同一服务还提供[接口文档](http://127.0.0.1:8002/docs)。另开终端运行 `python3 start.py health --profile demo` 查看状态，运行 `python3 start.py stop --profile demo` 正常停服。
- 日常库继续使用 `python3 start.py --profile local`。持久库的检查、启动、备份、停服均需指定对应环境。未配置部署变量时，`start`、`health`、`stop` 默认针对临时演示。已有部署环境变量或自定义数据路径沿用原设置。
- 离线查阅请在本机双击[打开即看.html](打开即看.html)。五份[专题报告](reports/)与[结果数据](结果数据/)是随包快照，后续数据请从系统导出。

启动时检查 `web/dist/index.html`、Vite 构建清单、入口和各页面的脚本与样式。遇到资源缺失或为空，优先重新取得相同版本的完整交付包。开发者可在 `web/` 下依次运行 `npm ci` 和 `npm run build`，然后返回根目录重新检查并启动。打包时包含 `web/dist/.vite/manifest.json`。

## 断网更新与答辩演示

1. 在装好依赖的联网电脑上运行 `python -m scripts.capture.sales_month 2026-10 --live --output capture-oct` 可复核已发布的 10 月全榜。补采新月份时换成下一个已结束月份并使用新目录。仅在完整核验通过后生成 `.nev-sales.json`，空榜不计为零销量。
2. 在演示电脑进入「管理后台 → 数据采集任务 → 离线销量包」。从可信设备复制月包至页面显示的目录，或选择文件并点击「校验并暂存」。可点「立即离线更新」验证。重复包不增加记录。原始数据和基准版保持不变。
3. 「定时更新」选择「仅离线」，勾选启用、设置周期并保存。服务启动时及随后每分钟检查本机目录，有新包即自动校验并导入，到期再复查。没有新包就保留旧数据。若需要同时联网补采，选择「自动」。首次安装依赖和外站抓取仍需网络，已部署的分析、预测、报告与离线更新可在本机完成。

可选的外部收件目录适合离线演示。启动前将 `NEV_SALES_FEED_DIR` 设为可信移动介质或本地同步目录的绝对路径。采集端在 `--live` 或 `--pack` 命令后加 `--deliver-to "已接入的目录"`，完整月包通过核验后才投递。服务仅在运行且计划启用时自动检测。

采集证据与复核步骤见[离线更新与实采验收](docs/销量离线更新与实采验收.md)。软件需求和设计图见[毕业设计需求与系统设计](docs/毕业设计需求与系统设计.md)，功能与测试结果见[改造验收记录](docs/毕业设计改造与验收.md)。

## 门店如何试算补货

分析员或管理员可以从「需求预测」生成单车报告，或在「报告中心」打开可重跑的单车档案，展开预测表下方的「经销商库存试算」。

1. 选一个预测月作为起点。填该月月初可售库存、月末库存目标、从下单到到货需要的整月数。
2. 逐月填销售之前能确定到货的数量，并填本店预计需求。可直接从 Excel 粘贴「月份、确定到货、门店需求」三列，月份用 `YYYY-MM`。需求空白时须另填本店假设份额。
3. 比较仅靠确定到货时的缺车量和追加后的缺车量，检查提前期内来不及补货的月份，导出试算 Excel。关闭报告前请自行保存工作簿，门店输入不会写回原实验。

已过的月份只用于复盘。库存按月滚动，无法反映月内到货顺序。门店需求来自使用者的假设，操作不会生成实际订单。详见[口径和适用范围](docs/质量目标与持续验收.md#库存试算)。

## 开发与测试

激活虚拟环境，macOS 和 Linux 运行 `source .venv/bin/activate`，Windows 命令提示符运行 `.venv\Scripts\activate.bat`。前端重建使用 npm 和 Node.js，支持 22.18.0 起的 22.x 及 24 以上版本（含 24）。浏览器测试默认使用本机 Chrome，也可按[前端说明](web/README.md)指定 Chromium 或 Edge。

```sh
python -m pip install -r requirements-dev.txt -r requirements-optional.txt
python -m pip check
python -m playwright install chromium
python -m ruff check backend scripts tests web/tests start.py
python -m ruff format --check backend scripts tests web/tests start.py
ty check backend --error-on-warning
python -m compileall -q backend scripts tests
cd web
npm ci
npm audit
npm run lint
npm run check:python
npm run check:spelling
npm run format:check
npm run typecheck
npm run build
cd ..
python -m pytest -q
python web/tests/browser_vue.py --channel chromium
python web/tests/browser_research.py --channel chromium
python web/tests/browser_concurrency.py --channel chromium
python web/tests/browser_workspace.py --channel chromium
python web/tests/browser_market.py --channel chromium
python web/tests/browser_reports.py --channel chromium
python web/tests/browser_graduation.py --channel chromium
python web/tests/browser_energy.py --channel chromium
python web/tests/browser_accessibility.py --channel chromium
python web/tests/browser_inventory.py --channel chromium
python web/tests/browser_desktop.py --channel chromium
python web/tests/browser_offline.py --channel chromium
python web/tests/browser_offline.py --channel chromium --feed
python -m scripts.audit.recommendation_study --verify
python -m scripts.audit.rolling_study --verify
python -m scripts.audit.forward_study --verify
python -m scripts.audit.peer_study --verify
python -m scripts.audit.peer_ablation
python -m scripts.audit.peer_study --score
```

## 文档

- [第一阶段改造与验收](docs/第一阶段改造与验收.md) · [前端说明及浏览器回归](web/README.md)
- [答辩演示](docs/答辩演示流程.md) · [部署、备份与恢复](docs/本机部署与备份恢复.md) · [任务调度与采集](docs/任务调度与采集运维说明.md)
- [数据资产与离线复核](docs/数据资产管理说明.md) · [历史销量修订](docs/历史销量核验.md) · [高值销量](docs/高值销量复核.md) · [参数来源](docs/参数清洗与来源.md)
- [预测实验方法](docs/实验方法与结果.md) · [教师数据与电池情景](docs/研究数据与实验说明.md) · [补证来源](docs/市场预测补数核验清单.md) · [实验与报告](docs/实验记录和报告说明.md)
- [系统设计](docs/系统设计与接口说明.md) · [API 与角色权限](docs/API兼容性清单.md) · [SQLite 迁移](backend/db/migrations/README.md)
