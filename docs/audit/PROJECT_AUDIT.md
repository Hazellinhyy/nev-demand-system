# 新能源汽车市场需求预测系统分析与设计 · 项目审计

**Phase 0　2026-12-28　上海时间　基线 `28905c0`**

## 1. 结论与交付范围

**建议保留当前架构和业务主流程。下一阶段先处理车型身份、证据时间和数据质量，再扩大预测。** 已有系统可以本机运行，能从原件生成市场视图、滚动回测、保存实验、发布报告并核对后到实绩。主要缺口在于跨来源车型关联、训练时可用信息、独立评价、实验管理和可追溯决策。常规回归通过不能证明新增研究要求已满足。

| 项目 | 本轮核验结果 |
|---|---|
| 源码与接口 | Vue 14 条业务路由、12 个页面组件。FastAPI 14 个业务路由模块，77 个路径、80 个方法与路径组合，75 个能定位到 Vue 调用点 |
| 实库 | local、demo 各 14 张业务表，另有迁移表和内部表。各 18 个索引、4 条物理外键，0001–0008 结构与脚本摘要一致。两库及 9 份备份通过核验 |
| 数据 | 扩展版覆盖 2015-01 至 2026-10 的 142 个月，71,717 行。新能源子集 17,014 行、706 个车系名称，262 个满足当前外推门槛 |
| 研究 | 9 个比较候选、车群试验、两类专题。本轮重训 Model Y，复核四车、电池和固定档案。多个车系与起点的共同比较主要覆盖 3 个月 |
| 工程 | 本机 pytest 526 项通过，无跳过。12 个 Chromium 脚本共执行 13 次，均通过。前端重新生成的 52 个文件与交付包一致 |
| 边界 | 只新增下列七份文档。未变更题目、业务代码、测试、构建包、数据库、原始数据或实验档案。未实施 Phase 1，不切分支、不提交、不推送 |

### 本阶段变更文件

| 文档 | 用途 |
|---|---|
| [PROJECT_AUDIT.md](PROJECT_AUDIT.md) | 本文，冻结点、现状、数据对账、风险、实跑结果和复核方法 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 部署图、代码分层、来源和发布链路、权限、备份及运行边界 |
| [DATABASE_DICTIONARY.md](DATABASE_DICTIONARY.md) | 16 张物理表、132 列、索引、物理与逻辑关系、实库和备份检查 |
| [API_INVENTORY.md](API_INVENTORY.md) | 全部业务接口、参数、角色、调用点、OpenAPI 差异与权限探测 |
| [FEATURE_INVENTORY.md](FEATURE_INVENTORY.md) | 全部页面、八个目标模块、七类报告、复用及缺口、三角色业务复核 |
| [EXPERIMENT_BASELINE.md](EXPERIMENT_BASELINE.md) | 真实指标、留出与滚动窗口、模型重训、消融、未决实绩和复现命令 |
| [UPGRADE_ROADMAP.md](UPGRADE_ROADMAP.md) | 分阶段任务、验收依据、回退与论文材料计划 |

## 2. Git 与运行基线

检查使用当前工作树、本地 Git 引用、实库只读连接及随包证据。未执行远端同步，以下分支关系仅代表审计时本地引用。

| 对象 | 记录 |
|---|---|
| origin | [Hazellinhyy/nev-demand-system](https://github.com/Hazellinhyy/nev-demand-system) |
| 起始状态 | `verification/nev-graduation-20261226`，跟踪的同名 origin 引用与 HEAD 一致。起始无暂存、未暂存或未跟踪改动。639 个跟踪文件，HEAD 可达 70 个提交 |
| 提交 | `28905c09c967c94ced15864c610d9b5c315ad17a3cf5185a0731349761beeacb`，2026-12-28 15:23:49 +0800 |
| 树 | `9b1c7f26ed80eadfaec23d8472e84db983141d2200f86d815547c24ec2fdc559`。本地 Git 对象格式 SHA-256 |
| 分支差异 | 本地 main 为 `1b1bdb8`，比 origin/main 的 `690f7ad` 多 6 个提交。HEAD 在两者之后分别多 29、35 个提交。远端默认引用 origin/HEAD 指向 origin/main。验收切至 main 会漏掉后续功能 |
| 历史阶段 | 本地 11 个分支。stage-1 至 stage-8 和 feature/forecast-reports-stages-9-11 对应的上游均显示 gone。9 个历史标签中 `stage-0-baseline` 为 `854a773`，与本轮冻结点不同 |
| 近期关键提交 | `28905c0` 临时答辩隔离，`93993b5` 验收证据，`a961dc9` 兼容检查，`71299a2` 月包上传审计恢复，`71200ee` 库存计划，`2886f72` 车群实验，`681458a` 待核对预测，`cd43c18` 新候选和九期检验 |
| 忽略资产 | [.gitignore](../../.gitignore) 排除运行库、运行目录、上传、更新、日志、备份、复查产物、.venv 与 web/node_modules。源代码检出不能还原本机账号与已保存实验 |

本次按提交、数据及依赖摘要冻结证据，沿用已有 Git 历史，未另建标签。最初默认 demo 端口 8002 已有监听，未停服或复用该服务。临时副本改用 18531 完成启动检查，浏览器脚本使用独立回环端口和临时库。

### 关键文件指纹

以下均为 SHA-256。原件与派生表按字节校验。市场版本摘要标识组装后的视图，详见 [实验基线](EXPERIMENT_BASELINE.md)。两套本机库的精确字节数和摘要见 [数据库字典](DATABASE_DICTIONARY.md)。

| 资产 | SHA-256 |
|---|---|
| `data/raw/monthly_vehicle_sales.xlsx` | `64ba1f070cad43db45c2786d34e82c0af1d510603947f649a8994b2976b7813d` |
| `data/raw/autohome_vehicle_specs.csv` | `34ccb60fc1734d0fa25fd2b9e24f6b0af9770d4f09a626aefb8a1e93a4399fff` |
| [研究清单](../../data/research/manifest.json) | `3f7bf652e684645172c6d9a3492f0ae80b5e4c10c166d14bc90e341bbd405efc` |
| `evidence/full/历史存档_教师列.csv` | `186617ecf6843aec10b04de1d07f118e66a75f41c0b2cdc3190c0739e644bd9c`，LFS 实体 106,287,480 字节 |
| `requirements.txt` | `00e0f8f079a4073841ed9903cc7119bcc9015eba3a736b61b9cd43e5182fec1d` |
| `requirements-dev.txt` | `a638da84250e803de6025bab7c13ebaab126d0ded70c9c46565b75a4e7634a00` |
| `requirements-optional.txt` | `d6a71206d7e9e792c3c11167be426e64f6ecae45ffd6d1a8b7108879ee911ab0` |
| `web/package-lock.json` | `70a3f5a092e3ffcdaeb65b2d7ee10043be68a4c93385ed03b94664601d7f41d7` |

## 3. 来源、处理和数据对账

**车系榜单月销量是市场需求的代理观测指标。** 数据不能直接测量未满足的真实需求，榜单未明确区分零售和批发，也没有全国总体代表性保证。样本销量、行业装车量、库存假设和预测值须分开。

### 销量从原件到发布

1. 教师销量工作簿包含一个汇总页和 137 张月表。汇总页去表头后读取 68,950 行，按对应月表名称筛出 68,678 行，排除 272 行分隔内容。逐月比较 137 张表均与汇总页对应记录相同，不重复拼接。原始销量合计 263,088,379 辆。
2. [五月修订](../../backend/domain/may_reconcile.py) 复核 609 行，七列一致 525 行。差异含仅报价 61、名称或厂商 14、并列调序 8、重复缺项 1。修订后七列一致 541 行，历史报价仍有差异，当月合计保持 1,522,225 辆。
3. [历史重复核验](../历史销量核验.md) 涉及 36 月 53 组，42 组在同销量组内补回归属、11 组按编号分列。范围包含基准与网页增量，不能全部算进基准。剔除 26 条无名行共 2,135 辆。[高值核验](../高值销量复核.md) 复核 143 条，86 条修正、11 条剔除、46 条维持，净减少 7,758,289 辆。均有指定原件和规则，不能外推为以后所有高销量均异常。
4. [鸥维榜单归档](../../evidence/live/) 的 2026-05 用于核对，06 至 10 月按顺序新增 3,076 行、7,893,718 辆，含 8、9 月共 4 条已核对归属修订。空榜不入库。两运行库与新建库的五个月榜单摘要及在售配置指纹序列一致。
5. 数量核算为 68,678 − 26 − 11 + 3,076 = **71,717 行**。销量核算为 263,088,379 − 2,135 − 7,758,289 + 7,893,718 = **263,221,673 辆**。离线交付的全量七列、新能源七列以及分析表的月份、排名、名称、销量、厂商、能源和依据七字段逐行复核，差异均为 0。七列原名和分析别名按各自导出定义比较。

[10 月实采复查](../验收样例/2026-10实采复查.json) 的 32 页、629 行、1,647,263 辆通过可见文本重算，整月行摘要与原快照一致。[12 月 23 日检查](../verification/2026-11月榜检查.json)、[12 月 26 日复查](../验收样例/2026-11空榜复查.json)与[同日二次复查](../验收样例/2026-11空榜二次复查.json)均为 2026-11 未发布。**本轮没有访问外站重新采集**。只能确认现有证据和运行库的截止月，无法由这些材料判断审计当天外站是否已更新。下一常规待采月仍是 2026-11。

### 配置、研究和来源限制

- `data/raw/autohome_vehicle_specs.csv` 虽在 raw 目录，实际与 [清洗主表](../../evidence/full/汽车之家_清洗主表.csv) 相同，GB18030 编码。历史 [核验统计](../../evidence/full/facts.json) 记载输入 10,653 行。原始教师配置 CSV 未随包，本轮能从现存证据复核清洗主表 9,851 行 × 1,689 列和配置编号，不能独立复验全部原值修改。
- 汽车之家目录、在售页、停售年款与 [历史资料](../参数清洗与来源.md) 证据层次不同。7,277 个目录编号、1,462 页在售快照、13,213 个有效新增配置和 71 个问题项不可当作同一计量单位。与清洗主表合计 23,064 个配置。市场主视图只取 7 个配置字段，树模型当前仅使用销量滞后与均值。
- [能源时间线](../../backend/domain/energy.py) 依车系、厂商、上市月或存档月标注。纯电动、插混、增程、氢燃料及多种候选均为新能源时计入新能源。燃油与新能源并存时保留待核验。分类范围以 [字典](../../backend/domain/energy_types.py) 为准，当前“氢燃料”7 行，“氢燃料电池”0 行，两者在代码中不同类。
- [研究资料](../../data/research/) 包含四份车型工作簿、一份动力电池工作簿、补证 JSON 与摘要清单。专题资料中较晚的个别实绩或行业指标不能替代市场全榜。用户上传和研究补充版与系统销售版本独立。

### 两个市场版本的复算结果

| 指标 | baseline | extended |
|---|---:|---:|
| 全动力观测月 | 2015-01 至 2026-05，共 137 月 | 2015-01 至 2026-10，共 142 月 |
| 全动力行数 / 辆数 | 68,641 / 255,327,955 | 71,717 / 263,221,673 |
| 全动力车系名称数 | 1,689 | 1,758 |
| 能源已识别行数 / 行覆盖率 | 45,681 / 66.55% | 48,161 / 67.15% |
| 已识别能源的销量 / 销量加权覆盖率 | 159,355,918 / 62.41% | 165,474,471 / 62.87% |
| 未匹配 / 动力混合待核 / 其他未知行 | 16,434 / 6,526 / 0 | 16,540 / 7,016 / 0 |
| 可归类的新能源行数 / 辆数 | 15,231 / 43,367,065 | 17,014 / 48,318,643 |
| 新能源观测起点 / 月数 | 2016-04 / 122 | 2016-04 / 127 |
| 新能源名称数 / 厂商数 | 648 / 127 | 706 / 129 |
| 新能源末月销量 / 环比 / 同比 | 918,783 / +13.10% / −6.36% | 1,075,923 / +3.08% / −11.13% |
| 新能源可外推 / 可比较且可外推 | 245 / 144 | 262 / 150 |
| 全动力缺车型 ID / 无有效报价行 | 4,337 / 13,934 | 7,413 / 13,946 |
| 全动力品牌未识别行数 / 辆数 | 8,605 / 21,920,515 | 8,933 / 22,487,631 |

两个末月不同。版本差额同时受月份和证据变化影响。行覆盖率按已归类能源行数除以全版行数，销量加权覆盖率按这些行销量除以全版销量。**覆盖率无法说明分类准确率**。缺乏逐车、逐月、逐动力的独立销量真值。

## 4. 优先风险与实施判断

| 优先级 | 证据和影响 | 处理顺序 |
|---|---|---|
| 高 | 增量 3,076 行车型 ID 全空，且各来源编号不同。eπ007、eπ008 跨厂商名。只按连续月份得到 264 个外推候选，按接口排歧后 262 个 | Phase 1 建稳定实体和有证据的别名、生效区间及冲突队列。缺证保留待核 |
| 高 | 扩展版未分类 23,556 行。其中 9,539 行早于证据，7,001 行缺有效依据，7,016 行多种动力待核。按新能源子集再算覆盖率会掩盖缺口 | Phase 1 同时揭示全版、筛选范围及影响销量，试算与正式发布隔离 |
| 高 | 扩展版新增新能源 1,783 行，其中新月份 1,782 行、4,951,178 辆，另有 2026-04 第 376 名银河A7 EV 400 辆由未匹配变为纯电动，证据为在售 #76552。新增配置采于 2026-12-21。销量和报价差异表没有体现该项动力重分类 | Phase 1 记录观测、发布与取得时间。Phase 2 只向当时可用的特征开放训练，单列回顾研究 |
| 高 | 对比页用留出 RMSE 排名并允许带入预测。同一窗口参与了选择。Model Y 本机 SARIMA 未收敛，入选季节性朴素，和旧档排序不同。九期三步比较中固定加权 MAE 1,312.996 辆，低于稳健推荐 1,360.789 辆 | Phase 2 分离验证与独立检验，固定代码、依赖和候选。给出同窗基线及失败数，不承诺某模型最优 |
| 高 | 兼容摘要可发布但不能重跑。研究档案缺统一代码版本、运行状态和独立切分记录。四车特征修正未降低任一车系 WAPE，尚无主流程区间覆盖检验 | 即日起论文取数排除纯摘要。Phase 2 增补正式实验与发布约束、特征及区间检验 |
| 中 | 六个核心字段共 430,302 个位置，空白报价 21 个，完整率两位小数显示 100.00%。另有 13,925 个零区间，车型 ID 未纳入该指标。新能源子集 752 行无有效报价，1,241 行无法归属品牌 | Phase 1 区分非空与业务有效性，分带和集中度必须披露未归属项 |
| 中 | 缺月信号 2,057 行、波动信号 6,166 行、身份歧义涉及 1,210 行。信号可重叠，不能相加当作错误数。库存输入来自门店假设 | Phase 3 用证据、阈值、影响和反例设计可解释规则，避免由单次波动直接推断需求变化 |
| 中 | 部分文件响应文档与实际类型不同，旧写入口存在可选版本校验。只有完整单车报告支持 PDF。重新克隆仓库后缺少本机归档，部分研究依赖随包文件 | Phase 4 完善接口、双格式报告和角色控制。Phase 5 按干净环境、备份和跨平台回归交付 |

## 5. 本轮实跑与边界

**环境**　macOS 26.6.2 arm64。Python 3.12.12、SQLite 3.50.4、FastAPI 0.168.4、Uvicorn 0.58.0、Pydantic 2.14.4、pytest 9.2.0、Playwright 1.66.1、Chromium 161.0.8219.4。模型依赖见实验基线。默认 shell 的 Node 20.20.2 低于 [声明范围](../../web/package.json)，本轮仅在测试进程切到已安装的 Node 22.23.3、npm 10.9.9。Vue 3.5.48、Pinia 3.0.4、Vue Router 4.6.5、Vite 7.3.8、TypeScript 5.9.3。

**隔离方式**　按 `git ls-files -z` 在临时目录复制 639 个工作树文件，含真实 LFS 内容。复用项目已安装的 .venv 和复制的 node_modules，构建到额外空目录。测试库、日志及复核输出与本机库分开。数据库核查使用只读连接。未更改业务代码或现有测试，未安装或升级依赖。既有测试使用的固定响应只验证界面分支及异常处理，市场统计和实验结果来自实际文件和库。

| 检查 | 本次结果 |
|---|---|
| Git LFS 与文件 | `git lfs fsck` 通过。实体大小与 SHA-256 均匹配提交内指针。两套原库、data/raw、data/research、LFS 实体、三份 Python 依赖声明及前端锁文件共 16 项摘要前后一致 |
| 部署 | 初次在默认 8002 检查因端口占用未通过。临时副本 `start.py check --profile demo --port 18531` 通过，含工作簿及补证摘要。桌面脚本以临时实例启动与停服，完成备份验证和隔离恢复演练 |
| Python | pip check 无依赖冲突。Ruff 检查通过，格式检查覆盖 229 文件。ty 检查后端通过，compileall 无报错，Pyright 0 错误、0 警告 |
| Vue | npm ls --depth=0、lint、format:check、check:spelling、build 通过。CSpell 297 文件、0 问题。build 含 vue-tsc --noEmit。递归 diff 含清单和静态文件，差异 0 |
| 全量 pytest | 60 个测试模块，526 通过、0 失败、0 错误、0 跳过，用时 203.61 秒。JUnit 计数中 tests/api 32 个模块共 237 项，其他 28 个模块共 289 项 |
| 采集与历史整理 | `scripts.audit.audit_*` 的 history、may、groups、high、specs、extension、full 共 7 项退出 0。最后一项使用清洗主表复核，输出摘要与随包主表相同。没有使用缺失的教师原始配置 CSV |
| 路由与角色 | OpenAPI、实际注册与清单逐项一致。隔离库额外执行 216 次拒绝、4 次允许、2 次非法版本头检查，符合预期。另验证单车报告保存、后到核对、发布、下载、撤回与兼容摘要 |
| 算法与实验 | recommendation_study、rolling_study、forward_study、peer_study 四个 --verify 通过。另按真实样本重跑基准与专题。验证已有多车预测记录不等于全部历史模型重新拟合 |

### 浏览器专项

以下均为 `web/tests/browser_*.py --channel chromium` 的本机退出结果。各自拉起临时服务。脚本数与用例数分开统计，未合并进 pytest 总数。

| 脚本名后缀 | 重点 | 结果 |
|---|---|---|
| vue | 多角色、版本、质量、预测与比较、上传及发布，13 个导航路由 × 1440、1024、768、390 像素 | 通过 |
| research | 四车与电池、保存、Markdown、Excel、重跑 | 通过 |
| concurrency | 双终端身份、首改、审计、退回与权限变化 | 通过 |
| workspace | 计划和资产冲突、切版、迟到响应、失败与空态。部分场景拦截响应 | 通过 |
| market | 月区间、排行、搜索、详情往返及 CSV | 通过 |
| reports | 真实报告、键盘筛选、分页与撤回 | 通过 |
| graduation | 品牌、详情、推荐、多车、报告、实绩核对、离线包及车群实验 | 通过 |
| energy | 两版能源补证、证据文件、筛选、明细与 CSV | 通过 |
| accessibility | axe-core 4.14.1，14 页及展开状态，1440 与 390 像素等共 41 次自动检查 | 通过 |
| inventory | 粘贴与参数校验、库存滚存、Excel、试算摘要及跨账号清空 | 通过 |
| desktop | macOS 启动入口、中文路径、备份演练、showcase 三角色登录及持久库隔离 | 通过 |
| offline | 本机目录投递已有 10 月真实月包，从 9 月自动更新到 10 月，首页刷新实测 90.0 秒 | 通过 |
| offline --feed | 只读外部目录投递同一月份，自动计划触发，首页刷新实测 60.0 秒 | 通过 |

两个刷新时间为单次观察值，受轮询时机影响。未运行 Windows、Linux、其他浏览器引擎或实时外站采集，未测试从空缓存联网安装依赖。现有 [GitHub Actions](../../.github/workflows/ci.yml) 为 main 推送、拉取请求及手动触发配置 Ubuntu 主检查与 Windows、macOS、Ubuntu 桌面矩阵。矩阵配置及仓库内历史报告不能充当本次跨平台实测。

### 对目标 15 类测试的覆盖判断

| 验收项 | 可复用入口（相对 tests/，省略 test_ 与 .py） | 后续仍需验证 |
|---|---|---|
| 1 采集、2 清洗、3 车型关联 | api/sales_sources、api/sales_replay、api/history_sales、api/may、api/high_sales、api/energy、api/autohome、offline_* | 更新后全链来源、逐批差异、稳定实体、有效区间与实际可知时间 |
| 4 市场统计 | api/market_analysis、api/market_evaluation、api/market_vehicle、api/market_provenance | 新分带、集中度、生命周期、覆盖与份额分母 |
| 5 预测、6 时间切分、7 滚动回测、8 指标 | api/forecast、api/forecast_initialization、model_recommendation、api/rolling_study、peer_study、research | 全周期多个独立外层起点、验证期融合、A/B/C 统一样本、六项核心指标边界 |
| 9 区间、10 实验记录 | reports、api/single_report、api/forecast_outcomes、research_restore | 现有档案覆盖部分第 10 项。第 9 项缺预测区间算法及独立覆盖验证 |
| 11 决策、12 权限 | inventory、api/inventory_plan、api/permissions、api/request_integrity、api/update_authorization | 机会和风险规则、建议证据、摘要发布、参数权限与访问日志 |
| 13 报告、14 前后端集成、15 浏览器 | single_export、api/single_report、application、web_build、web_budget 及上述浏览器脚本 | 七类双格式回读、跨版与角色一致性、新入口和多平台验收 |

## 6. 独立复核

从冻结提交的全新副本或隔离副本执行，保留已物化的历史存档及上列依赖。下列命令按 macOS / Linux shell 编写，假设在副本根目录、已激活项目环境、选好受支持 Node、已安装前端依赖与 Chromium。勿指向正在运行的库或真实外部收件目录。启动检查端口可换为其他空闲端口。

```bash
set -e
unset NEV_PROFILE NEV_DB_FILE NEV_UPLOAD_DIR NEV_UPDATES_DIR NEV_SALES_FEED_DIR
unset NEV_RESEARCH_DIR NEV_BACKUP_DIR NEV_LOG_DIR SALES_FILE SPECS_FILE
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
out="$(mktemp -d)"
python -m pip check
python start.py check --profile demo --port 18531
python -m ruff check backend scripts tests web/tests start.py
python -m ruff format --check backend scripts tests web/tests start.py
ty check backend --error-on-warning
python -m compileall -q backend scripts tests
(
  cd web
  npm ls --depth=0
  npm run lint
  npm run check:python
  npm run check:spelling
  npm run format:check
  npm run build -- --outDir "$out/rebuilt"
  diff -qr dist "$out/rebuilt"
)
python -m pytest -q -ra --durations=8 --junitxml="$out/pytest.xml"
for name in history may groups high specs extension full
do
  python -m "scripts.audit.audit_$name"
done
for suite in vue research concurrency workspace market reports graduation energy accessibility inventory desktop offline
do
  python "web/tests/browser_$suite.py" --channel chromium
done
python web/tests/browser_offline.py --channel chromium --feed
```

下段代码只读取仓库内证据，并用项目自带的临时库装配视图。可单独核对第 3、4 节的核心数字。若后续规则改变，应切回冻结提交对比。

```python
import csv
from collections import Counter
from pathlib import Path
from scripts.snapshot import isolated_snapshot

def records(filename):
    with (Path("结果数据") / filename).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.reader(f))[1:]

with isolated_snapshot("extended"):
    from backend.services import market_service as m, sales_publication as pub
    from backend.services.market_brand import with_brands, UNKNOWN_BRAND
    from backend.services.quality_service import _diagnose
    from backend.domain.market_metrics import valid_prices
    for snapshot in (m.BASELINE, m.EXTENDED):
        frame = snapshot.sales
        quality = _diagnose(snapshot)
        print(m.get_overview("新能源汽车", snapshot=snapshot))
        print(quality.fields, quality.usability, Counter(snapshot.reasons))
        for rows in (frame, m.filtered_sales("新能源汽车", snapshot)):
            brands = with_brands(rows)
            unknown = brands[brands.brand == UNKNOWN_BRAND]
            print("无编号、无报价、品牌未识别行和销量",
                  rows.vehicle_id.map(m.vehicle_code).eq("").sum(),
                  valid_prices(rows).isna().sum(), len(unknown), unknown.sales.sum())
    old, new = m.BASELINE.sales, m.EXTENDED.sales
    changed = old.energy_type.ne(new.iloc[:len(old)].energy_type)
    print(old.loc[changed], new.loc[old.index[changed]])
    full = [list(map(str, r)) for r in pub.published_rows(m.EXTENDED)]
    nev = [full[i] for i in m.filtered_sales("新能源汽车", m.EXTENDED).index]
    assert full == records("车型月销量_2015-01至2026-10.csv")
    assert nev == records("新能源预测样本_七列.csv")
    analysis = [[r.month.strftime("%Y-%m"), str(r.rank), r.vehicle, str(r.sales),
                 r.maker, r.energy_type, r.energy_note] for r in new.itertuples()]
    assert analysis == [r[:7] for r in records("分析用销量与能源依据.csv")]
    print("全量、新能源、分析表对账通过", len(full), len(nev), len(analysis))
```

权限探测、数据库逐列检查、实验复算的命令分别放在对应文档末尾。下一阶段按 [升级路线](UPGRADE_ROADMAP.md) 先核对原件、实体和版本回放，保留本轮结果作为兼容对照。
