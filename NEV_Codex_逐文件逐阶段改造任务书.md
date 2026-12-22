# NEV Intelligence 新能源汽车市场分析与智能预测平台
## Codex 逐文件、逐模块、分阶段改造任务书

> 适用工程：用户提供的 `nev-demand-system.zip`，解压目录名 `nev-demand-system/`。  
> 基准版本：ZIP 内文件时间为 2026-12-22；README、START_HERE_CN.txt、docs/测试记录.md 中的交付说明以该版本为准。  
> 改造目标：在不丢失现有业务、数据证据、算法实验和历史核验成果的前提下，把当前本地分析工具升级为界面统一、模块清晰、可维护、可测试、可部署的正式业务系统。

---

# 0. 给 Codex 的最高级指令

你不是在新建一个同名项目，也不是在做一次性 UI 演示。你正在对一个已经包含真实数据、历史核验、网页采集、模型预测、用户权限和自动更新逻辑的现有系统做渐进式工程改造。

**必须遵守以下规则：**

1. **先读后改。** 每个阶段开始前先阅读本任务书、`README.md`、`START_HERE_CN.txt`、`docs/系统设计与接口说明.md`、`docs/测试记录.md`，再检查本阶段涉及的源文件。
2. **一次只做一个阶段。** 不得擅自把多个阶段合并执行；当前阶段验收通过后，才进入下一阶段。
3. **禁止推倒重写。** 不得删除 `backend/main.py` 后另起炉灶，不得把现有业务逻辑复制成一套新逻辑后弃用旧逻辑，不得为了改 UI 而重写采集、清洗或预测算法。
4. **先建立 Git 分支和回滚点。** 开始改造前检查 Git 状态；若目录不是 Git 仓库，先向用户说明并建议初始化。不得覆盖用户未提交的改动。
5. **保持接口兼容。** 现有 `/api/...` 路径、HTTP 方法、主要字段、角色限制、版本选择行为必须保持兼容。若确实需要新增接口，优先新增；若必须变更，先提供兼容层和迁移说明。
6. **保护数据。** 不得修改、重命名、删除、重新编码或覆盖原始数据、正式结果数据、核验材料、采集证据和离线 HTML 报告。禁止对这些目录运行批量格式化、自动清洗或覆盖导出。
7. **不伪造功能。** 前端按钮必须有真实 API 和真实业务逻辑支撑。没有实现的能力必须标记“规划中/未启用”，不得用假数据、固定数字、定时器模拟进度或静态成功提示冒充。
8. **不改变数据口径。** 销量仍然只是市场需求的近似观测值；不得在文案中将销量直接宣称为真实潜在需求或全国总需求。能源识别、历史别名、同名不同编号、缺失月份、高值销量处理规则均不得擅自修改。
9. **不改变算法结论。** 不得擅自删除、替换或改名现有算法，不得修改训练/测试切分、指标定义、预测对象聚合规则或模型参数。算法升级必须单独立项并提供对照实验。
10. **每次修改必须有测试。** 修改前记录基线，修改后执行相关测试；不能执行的测试要说明原因，不得声称通过。
11. **禁止危险命令。** 不得运行 `rm -rf`、`git clean -fdx`、数据库清空、目录整体覆盖、批量删除或无确认的数据迁移。数据库变更前必须备份。
12. **保留本地单进程约束。** 当前版本通过进程内数据版本、任务锁和调度线程管理状态。未完成跨进程锁、共享任务状态和数据版本持久化前，不得启用多个 Uvicorn worker，也不得把它部署成多 worker 模式。
13. **最终报告必须具体。** 每阶段结束输出：修改文件清单、每个文件修改目的、接口变化、数据库变化、测试命令和结果、未完成事项、回滚方法、是否影响数据和算法。

**工作方式：** 先给出本阶段实施计划和将修改的文件；用户确认或明确要求执行后再改。完成一个阶段就停止，不要自动继续下一个阶段。

---

# 1. ZIP 工程现状与准确基线

## 1.1 当前技术栈

- 后端：FastAPI、Uvicorn、Pandas、NumPy、scikit-learn、statsmodels、SQLite。
- 采集：Playwright、aiohttp、lxml；鸥维销量榜和汽车之家公开目录/配置页。
- 前端：原生 HTML、CSS、JavaScript、Canvas 图表，目前是单页后台。
- 数据库：`data/system.db`，保存用户、会话、上传数据集元信息、预测实验、增量快照、采集任务和调度配置。
- 运行方式：`python start.py`，本机默认监听 `127.0.0.1:8000`，单进程。
- 测试：pytest；ZIP 文档记载 64 项测试。当前执行环境中，选取的 9 项核心测试通过；全量测试在本次 120 秒检查窗口内运行到 23 个测试点后超时，不能据此认定全量通过或失败。改造时应重新完整执行并记录耗时。

## 1.2 当前最重要的工程事实

1. `backend/main.py` 约 54 KB，是当前核心入口，既负责数据加载/版本选择，也包含市场 API、预测算法、认证、权限、数据集、实验记录和报告导出。
2. `backend/update_center.py` 负责增量销量采集、快照入库、调度、任务记录和相关导出；它通过 `backend.main` 读取共享状态。
3. `backend/full_api.py` 负责全目录/历史年款采集、历史核验报告和参数清洗结果相关接口。
4. `frontend/index.html` 约 27 KB，包含市场总览、市场分析、预测、算法对比、数据集管理、数据更新中心、历史实验、用户管理和数据质量等页面区块。
5. `frontend/app.js` 约 49 KB，包含页面交互、接口请求、登录权限、预测、实验、数据更新和车型参数核验交互。
6. `frontend/style.css` 约 15 KB，已存在深蓝侧边栏、浅色内容区、卡片和图表样式，但需要统一设计规范和完善响应式体验。
7. `tests/test_api.py` 约 55 KB，是重要回归保护，覆盖认证权限、采集完整性、数据版本、历史核验、预测边界和导出等。
8. `data/raw/`、`结果数据/`、`evidence/`、离线 HTML 报告是本项目核心资产，不能当作普通临时文件。

## 1.3 当前前端已经存在的功能，不得误删

- 市场总览：KPI、月度销量趋势、能源分布、最新月份 TOP10。
- 市场分析：能源类型筛选、车型列表等。
- 车型预测：选择车型、预测期、生成预测、查看建模依据、MAE/RMSE/MAPE 和预测曲线。
- 算法对比：多算法统一时间切分对比、MAE/RMSE/MAPE/sMAPE、最佳模型展示。
- 实验记录：保存实验、查询记录、管理员发布/撤回、Excel/Markdown 导出。
- 数据集管理：CSV/XLSX 上传、登记、审核、删除；普通上传文件不会自动替换建模数据源。
- 数据更新中心：销量榜更新、定时任务、任务日志、快照和版本状态。
- 汽车之家参数中心：目录检索、指定车系采集、轮询补采、全目录/历史年款任务、逐字段对比和导出。
- 历史核验：历史销量、53 组逐月核验、45 条高值复核、5 月 84 条差异核验等材料导出。
- 用户权限：管理员、分析人员、普通查看用户三种角色。
- 数据质量：销量数据范围、能源识别比例和异常说明。

---

# 2. 文件保护清单：哪些必须保留，哪些可以重构

## 2.1 一级保护：默认只读，不得修改内容

以下文件/目录是数据和证据资产。除非用户明确提出“重新采集/重新生成/修订数据”，否则 Codex 只能读取、校验、引用，不得覆盖：

### 原始输入
- `data/raw/monthly_vehicle_sales.xlsx`
- `data/raw/autohome_vehicle_specs.csv`

### 正式交付数据
- `结果数据/车型月销量_2015-01至2026-10.csv`
- `结果数据/新能源预测样本_七列.csv`
- `结果数据/汽车之家_全部已入库配置.csv`
- `结果数据/分析用销量与能源依据.csv`
- `结果数据/新能源车系可用月份.csv`
- `结果数据/在售配置异常.csv`
- `结果数据/校验摘要.json`

### 采集和核验凭据
- `evidence/**`
- `历史销量_45条高值核验.html`
- `历史销量_53组逐月核验.html`
- `2026年5月销量_84条差异核验.html`
- `00_全目录与历史年款核验.html`
- `01_实测报告.html`
- `打开即看.html`

**禁止行为：** 统一编码、统一换行、CSV 重写、自动去重、自动补零、自动改名、重新排序、覆盖快照、修改摘要哈希、删除“看起来重复”的证据文件。

## 2.2 二级保护：业务逻辑核心，只能在测试保护下重构

这些文件可以做结构拆分，但不允许改变函数语义和数据口径：

| 文件 | 当前职责 | 改造要求 |
|---|---|---|
| `backend/energy.py` | 能源类型、车系规范化、按时间标注能源 | 保留规则和输入输出；先补测试，再迁移调用 |
| `backend/history_clean.py` | 历史销量基线、历史修订、唯一性检查 | 不改变修订规则、记录数和排名处理 |
| `backend/high_sales.py` | 高值销量替换、剔除和重新排名 | 不改变目标记录、差额规则和证据标签 |
| `backend/may_reconcile.py` | 5 月销量核验、分配修订、跨页重复检查 | 不改变 609 行对照及既定修订边界 |
| `backend/audit.py` | 原始文件摘要、对账、验收、统计 | 保留 SHA256 和验收口径 |
| `backend/oweidata.py` | 鸥维网页读取、分页、字段解析、来源限制、校验 | 不扩大访问范围，不降低校验门槛，不改变空榜判定 |
| `backend/autohome.py` | 汽车之家访问限制、目录/配置页读取和校验 | 不绕过访问限制，不扩大请求范围，不放宽身份校验 |
| `backend/param_data.py` | 参数主表读取、身份匹配、字段比较、分类 | 保留完整配置编号和车系身份约束 |
| `backend/clean_specs.py` | 参数清洗、冲突处理和重建 | 不自动填补不确定字段，不覆盖原始文件 |
| `backend/spec_center.py` | 参数快照、审核/暂存、入库、目录索引和导出 | 保留自动校验和异常隔离逻辑 |
| `backend/update_center.py` | 销量增量、快照入库、任务锁、定时调度 | 可拆 route/service，但不能改变事务边界、锁和完整月校验 |
| `backend/full_api.py` | 全目录/历史年款长任务 API | 可拆 route/service，但保留暂停续跑和质量门槛 |
| `backend/history_audit.py` | 历史年款/逐字段核验和报告构建 | 保留核验结果和来源链 |
| `backend/teacher_schema.py` | 历史数据归档和教师列结构转换 | 不改变导出列、顺序、编码和身份信息 |
| `backend/year_capture.py` | 历史年款采集规划和页面采集 | 保留采集计划、身份判定和续跑语义 |
| `backend/full_catalog.py` | 全目录提取、读取和遍历 | 不改变目录来源和筛选逻辑 |
| `backend/vault_reader.py` | 历史归档读取和索引 | 保留归档原件与索引对应关系 |

## 2.3 三级保护：入口和工具脚本，先保持原路径

以下文件用于启动、复算、核验、报告和数据构建。除非迁移后保留原入口兼容，否则不得移动或改名：

- 启动：`start.py`、`run_mac.command`、`run_mac_linux.sh`、`run_windows.bat`
- 数据核验：`audit_extension.py`、`audit_full.py`、`audit_groups.py`、`audit_high.py`、`audit_history.py`、`audit_may.py`、`audit_specs.py`
- 采集：`capture_high.py`、`capture_history.py`、`capture_may.py`、`capture_models.py`
- 构建/导出：`build_archive.py`、`build_increments.py`、`export_snapshot.py`、`extract_archives.py`、`make_report.py`
- 复验：`recheck.py`、`recheck_specs.py`、`benchmark.py`

如确实需要建立 `scripts/` 目录，应先新增包装入口，确保旧命令继续可用；不要在同一个阶段同时移动所有脚本。

## 2.4 可以重构的应用入口文件

| 当前文件 | 现状问题 | 目标 |
|---|---|---|
| `backend/main.py` | 入口、数据加载、API、认证、数据库、算法、导出耦合 | 分阶段拆为 app、router、service、repository、schema、core；保留兼容入口 |
| `frontend/index.html` | 多个业务区块堆在单页，导航和内容边界不够清晰 | 先保留现有 DOM ID 和业务区块，逐步组件化 |
| `frontend/app.js` | 页面状态、API、权限、任务和业务事件混在一个文件 | 按 api、auth、dashboard、forecast、experiments、datasets、updates、history、admin 拆模块 |
| `frontend/style.css` | 样式变量和组件规范尚未完整 | 建立设计 token、布局、组件和响应式规范 |
| `README.md`、`START_HERE_CN.txt`、`docs/*.md` | 随功能升级更新 | 每阶段验收后更新，不得先写不存在的功能 |

---

# 3. 逐文件模块地图：Codex 必须按此理解现有系统

## 3.1 后端主入口 `backend/main.py`

现有主要职责（迁移时按职责拆分）：

| 代码职责 | 当前函数/路由 | 目标模块 |
|---|---|---|
| 数据路径、加载、摘要校验 | `ROOT`、`DATA`、`SALES_FILE`、`SPECS_FILE`、`load_data()` | `core/config.py`、`services/data_loader.py` |
| 数据版本隔离 | `ACTIVE`、`scope()`、`view()`、`data_label()`、`versions()` | `core/version_context.py`、`services/data_version_service.py` |
| 市场查询 | `filters()`、`overview()`、`monthly()`、`top()`、`vehicles()`、`energy_distribution()` | `api/routers/market.py`、`services/market_service.py` |
| 健康和质量 | `health()`、`data_quality()` | `api/routers/health.py`、`services/quality_service.py` |
| 单模型预测 | `fit_forecast()`、`forecast()`、`_series_for_vehicle()`、`time_scope()` | `domain/forecasting/`、`services/forecast_service.py`、`api/routers/forecast.py` |
| 多算法对比 | `_lag_matrix()`、`_recursive_ml()`、`_predict_named()`、`_metrics()`、`compare_models()` | `domain/forecasting/algorithms.py`、`metrics.py`、`services/experiment_service.py` |
| SQLite 和表初始化 | `DB_FILE`、`db_conn()`、`init_db()` | `core/database.py`、`db/migrations/` |
| 密码和会话 | `_password_hash()`、`current_user()`、`require_roles()` | `core/security.py`、`api/dependencies.py`、`services/auth_service.py` |
| 用户管理 | `register()`、`login()`、`me()`、`admin_users()`、`update_user()`、`logout()` | `api/routers/auth.py`、`api/routers/admin.py`、`repositories/user_repository.py` |
| 数据集归档 | `list_datasets()`、`upload_dataset()`、`review_dataset()`、`delete_dataset()` | `api/routers/datasets.py`、`services/dataset_service.py`、`repositories/dataset_repository.py` |
| 实验保存和发布 | `save_forecast_run()`、`forecast_runs()`、`publish_forecast_run()` | `api/routers/experiments.py`、`repositories/experiment_repository.py` |
| 报告导出 | `export_experiment()`、`experiment_report()` | `services/report_service.py`、`api/routers/reports.py` |
| 页面入口 | `index()`、`app.mount('/static',...)` | `app.py` 或 `api/routers/pages.py` |

## 3.2 其他后端文件

| 文件 | 业务定位 | 处理方式 |
|---|---|---|
| `backend/update_center.py` | 月榜快照、数据更新、自动入库、定时调度、任务记录、核验导出 | 先保持原文件和路由；后续拆 `api/routers/update_center.py` 与 `services/update_service.py`、`services/scheduler_service.py` |
| `backend/full_api.py` | 全目录/历史年款采集、参数清洗、报告质量门槛、续跑 | 后续拆为 `api/routers/history_update.py` 与 `services/full_update_service.py` |
| `backend/spec_center.py` | 汽车之家快照校验、参数暂存、通过/隔离、活动参数读取 | 迁移调用，不改变身份和质量规则 |
| `backend/autohome.py` | 汽车之家访问控制和页面抓取 | 保留采集适配器边界 |
| `backend/oweidata.py` | 鸥维销量榜访问、分页、行解析和完整性校验 | 保留采集适配器边界 |
| `backend/energy.py` | 能源时间线和新能源标注 | 保留为 domain/data 纯逻辑模块 |
| `backend/audit.py` | 文件摘要、来源核验、对账和验收 | 保留为核验领域模块 |
| `backend/history_clean.py` | 教师基线和历史销量清洗 | 保留为历史数据规则模块 |
| `backend/high_sales.py` | 高值修订 | 保留为历史修订规则模块 |
| `backend/may_reconcile.py` | 5 月对账、分配和重复判定 | 保留为月份对账模块 |
| `backend/history_audit.py` | 历史年款核验、交叉表和归档导出 | 保留为历史核验模块 |
| `backend/param_data.py` | 参数身份、字段匹配和映射 | 保留为参数领域模块 |
| `backend/clean_specs.py` | 参数清洗与重建 | 保留为清洗模块 |
| `backend/teacher_schema.py` | 教师列结构、归档转换、导出 | 保留为格式兼容模块 |
| `backend/brand_index.py` | 汽车品牌目录读取 | 保留为采集辅助模块 |
| `backend/full_catalog.py` | 全目录和在售目录读取 | 保留为目录适配器 |
| `backend/full_report.py` | 全量参数核验报告生成 | 保留为报告生成模块 |
| `backend/vault_reader.py` | 历史压缩归档索引与读取 | 保留为归档读取模块 |
| `backend/read_configs.py` | 配置页面离线重放/读取 | 保留为核验工具模块 |
| `backend/year_capture.py` | 年款采集计划、替代页和采集 | 保留为采集工作流模块 |
| `backend/retry.py` | 瞬时异常重试判断 | 保留为通用重试规则 |
| `backend/oweidata.py` | 公开销量来源适配器 | 不得改为猜测/补全数据 |

## 3.3 前端当前页面区块

现有 `frontend/index.html` 的 DOM ID 是 `frontend/app.js` 的调用契约。第一阶段重构不得随意改 ID；若必须改，必须同步更新引用并增加页面测试。

| 当前区块/ID | 目标产品模块 | 主要改进 |
|---|---|---|
| `overview` | 市场驾驶舱 | KPI、最新月份、数据版本、更新时间、异常提醒 |
| `analysis`、`trendChart`、`energyBars` | 市场分析 | 趋势、能源结构、品牌/车型排行、筛选条件 |
| `forecast`、`forecastResult`、`forecastChart` | 预测工作台 | 条件配置、预测状态、依据、指标、结果解释 |
| `compare`、`compareResult` | 算法实验中心 | 算法比较、回测切分、模型状态、实验保存 |
| `datasets` | 数据资产中心 | 数据集登记、质量状态、来源、版本、详情 |
| `updates` | 数据采集与任务中心 | 采集任务、状态、进度、日志、失败原因、续跑 |
| `history` | 预测报告/实验记录 | 查询、查看、发布、撤回、导出 |
| `users` | 用户与权限中心 | 用户、角色、状态、最近登录、操作审计（新增） |
| `quality` | 数据质量中心 | 完整率、匹配率、异常数、来源和数据截止日期 |
| `authModal` | 登录注册 | 统一表单校验、错误反馈、会话过期提示 |
| `historyModal`、`specDialog` | 详情抽屉/核验详情 | 保留逐字段证据，优化可读性和移动端体验 |

## 3.4 根目录脚本、文档和数据目录

| 路径 | 用途 | 改造要求 |
|---|---|---|
| `start.py` | 建虚拟环境、安装依赖、启动 Uvicorn、服务就绪后打开浏览器 | 保留命令和默认地址；改造后仍能启动 |
| `run_mac.command`、`run_mac_linux.sh`、`run_windows.bat` | 跨平台启动器 | 保持可用；新增依赖要同步说明 |
| `requirements.txt` | 运行依赖 | 只增加必要依赖，不升级所有版本范围 |
| `requirements-optional.txt` | 可选 XGBoost | 保留可选安装语义 |
| `requirements-dev.txt` | 测试依赖 | 增加 lint/type/test 依赖前先评估安装成本 |
| `tests/test_api.py` | API、权限、数据、采集、预测和历史规则回归 | 作为核心回归测试，不得删减现有断言 |
| `tests/test_delivery.py` | 离线交付物检查 | 保留并扩展，不改成只检查文件存在 |
| `README.md` | 项目说明、数据口径、功能、运行和文件索引 | 随真实功能更新 |
| `START_HERE_CN.txt` | 用户快速启动说明 | 保持面向普通用户，路径和命令必须准确 |
| `docs/系统设计与接口说明.md` | 架构和 API 清单 | 每阶段同步接口、权限和数据流 |
| `docs/测试记录.md` | 交付验证记录 | 只记录真实测试结果和环境 |
| `docs/实验方法与结果.md` | 模型实验说明 | 算法变更时必须补充对照，不得静默改数字 |
| `docs/参数清洗与来源.md`、`docs/历史销量核验.md`、`docs/高值销量复核.md` | 数据来源和清洗规则 | 不得因 UI 改造改写事实和结论 |
| `docs/答辩演示流程.md` | 演示路径 | 页面改版后更新真实点击路径 |
| `data/system.db` | 本机运行数据库 | 备份和迁移；不提交、不清空 |
| `data/uploads/` | 用户上传文件 | 不得作为可信训练数据源自动导入 |
| `data/updates/` | 长任务生成的版本目录/工作区 | 不能随意清理，必须确认任务是否引用 |

---

# 4. 目标架构：最终应长成什么样

## 4.1 后端目标结构

采用**模块化单体（Modular Monolith）**，先不拆微服务。推荐逐步形成以下结构；不要一次性创建所有空目录。

```text
backend/
├── __init__.py
├── app.py                         # FastAPI app 工厂、lifespan、路由注册
├── main.py                        # 兼容入口：导出 app，兼容 uvicorn backend.main:app
├── core/
│   ├── config.py                  # 路径、环境变量、运行配置
│   ├── database.py                # SQLite 连接、事务、连接参数
│   ├── security.py                # 密码哈希、Token、认证校验
│   ├── version_context.py         # baseline/extended 请求级版本上下文
│   └── logging.py                 # 结构化日志和 request_id
├── api/
│   ├── dependencies.py            # 当前用户、角色依赖
│   └── routers/
│       ├── health.py
│       ├── market.py
│       ├── forecast.py
│       ├── experiments.py
│       ├── reports.py
│       ├── auth.py
│       ├── users.py
│       ├── datasets.py
│       ├── update_center.py
│       └── history_update.py
├── schemas/                       # Pydantic 请求/响应模型
│   ├── auth.py
│   ├── market.py
│   ├── forecast.py
│   ├── experiments.py
│   ├── datasets.py
│   └── tasks.py
├── repositories/                  # SQL 访问，不写业务算法
│   ├── user_repository.py
│   ├── dataset_repository.py
│   ├── experiment_repository.py
│   ├── task_repository.py
│   └── snapshot_repository.py
├── services/                      # 业务流程
│   ├── auth_service.py
│   ├── market_service.py
│   ├── data_loader.py
│   ├── quality_service.py
│   ├── forecast_service.py
│   ├── experiment_service.py
│   ├── report_service.py
│   ├── dataset_service.py
│   ├── update_service.py
│   └── scheduler_service.py
├── domain/
│   └── forecasting/
│       ├── algorithms.py
│       ├── metrics.py
│       └── validation.py
├── db/
│   └── migrations/                # 有版本号的增量迁移，不删除旧数据
├── energy.py                      # 迁移期保留原有数据领域逻辑
├── audit.py
├── history_clean.py
├── high_sales.py
├── may_reconcile.py
├── oweidata.py
├── autohome.py
├── spec_center.py
└── ...                             # 其他采集/核验模块按原路径保留
```

**关键兼容要求：** `uvicorn backend.main:app` 和 `python start.py` 在迁移期间都必须继续工作。`backend/main.py` 最终可以变成很薄的兼容入口，但只能在所有导入方和测试迁移完成后再收薄。

## 4.2 前端目标结构

短期先拆分当前原生 JS，避免与后端重构同时引入框架迁移风险。完成 API 稳定后，再迁移 Vue 3 + TypeScript + Element Plus。

### 短期：保留当前静态前端入口

```text
frontend/
├── index.html                     # 保留 FastAPI 静态入口
├── style.css                      # 全局样式入口
├── app.js                         # 临时兼容入口，负责初始化模块
├── styles/
│   ├── tokens.css                 # 颜色、间距、字号、圆角、阴影
│   ├── layout.css                 # 侧边栏、顶栏、内容布局、响应式
│   ├── components.css             # 按钮、卡片、表格、表单、弹窗、状态
│   └── pages.css                  # 各业务页面样式
└── js/
    ├── api/client.js              # 统一 fetch、Token、版本头、错误处理
    ├── auth/session.js            # 登录、退出、会话和角色
    ├── components/                # 表格、分页、状态标签、空状态、通知
    ├── pages/dashboard.js
    ├── pages/market.js
    ├── pages/forecast.js
    ├── pages/experiments.js
    ├── pages/datasets.js
    ├── pages/updates.js
    ├── pages/history.js
    ├── pages/users.js
    └── app.js
```

注意：若使用 ES Modules，必须同步正确配置静态文件 MIME、相对路径和脚本 `type="module"`，并在本地服务下验证；不能只用 `file://` 双击页面测试。

### 中期：Vue 3 迁移（单独阶段）

建议新建独立前端目录（例如 `web/`），使用 Vue 3 + TypeScript + Vite + Element Plus。先实现新旧页面并行，完成 API 和角色验收后再切换 FastAPI 的静态挂载。不得在同一阶段同时大改后端路由、数据库和前端框架。

建议页面路由：
- `/dashboard` 市场驾驶舱
- `/market` 市场分析
- `/forecast` 预测工作台
- `/experiments` 算法实验
- `/datasets` 数据资产
- `/tasks` 数据采集与任务
- `/reports` 报告与历史记录
- `/quality` 数据质量
- `/admin/users` 用户与权限
- `/admin/system` 系统运行状态

---

# 5. 最终产品模块与新增能力

以下是产品目标，不代表 ZIP 中已经全部实现。Codex 必须按阶段实现并通过 API，不得先画界面后补假数据。

| 产品模块 | 现有基础 | 本次新增/完善 | 验收要求 |
|---|---|---|---|
| 市场驾驶舱 | `/api/overview`、`/api/monthly`、`/api/top`、`/api/energy-distribution` | 展示当前版本、数据截止月、更新时间、异常提醒、筛选范围说明 | 所有 KPI 与 API 实时一致；无硬编码数值 |
| 市场分析 | 能源筛选、趋势、TOP10、车型列表 | 品牌/厂商排行、车型详情、时间范围筛选、图表空态 | 图表有数据来源和时间范围；筛选跨页一致 |
| 预测工作台 | `/api/forecast` | 分步配置、运行状态、预测依据、指标解释、限制说明 | 输出可复现；样本滞后时仍禁止外推 |
| 算法实验中心 | `/api/compare`、保存实验、导出 | 模型配置说明、时间切分、回测区间、模型失败详情 | 算法集合和评估口径不变；结果来源可追踪 |
| 数据资产中心 | `/api/datasets` 上传、审核、删除 | 数据源目录、版本、文件摘要、字段结构、质量状态、来源信息 | 上传归档不得自动成为训练数据；审核语义明确 |
| 数据采集与任务中心 | `/api/update-center/*`、`ev_runs` | 统一任务列表、任务详情、日志、进度、失败原因、重试/续跑 | 任务状态来自持久化记录，不可模拟 |
| 报告中心 | 实验记录、Excel/Markdown 导出、历史核验 HTML/CSV | 报告列表、报告详情、按条件筛选、下载 | 下载文件与后端记录一致；权限正确 |
| 数据质量中心 | `/api/data-quality`、采集校验 | 数据完整率、能源识别率、异常数、来源覆盖、版本对比 | 指标口径明确；不能用不具备的字段假造准确率 |
| 用户与权限中心 | admin/analyst/viewer | 权限说明、用户状态、会话失效、操作审计 | 后端每个受保护接口校验角色，不依赖前端隐藏菜单 |
| 系统运行中心 | `/api/health`、任务日志 | 服务健康、数据库状态、最近错误、磁盘和备份状态（可实现项） | 只展示真实检测结果；未实现项显示“未采集” |

## 5.1 预测和模型管理的边界

当前系统已有算法对比与实验记录，但不应把它包装成已经具备完整 MLOps 的“模型部署平台”。第一版可新增“模型目录/算法说明”功能，内容来源于代码中的真实算法注册信息：

- 算法名称、实现位置、依赖、参数、是否可用。
- 运行状态、评估指标、最近实验时间。
- 本次实验的训练区间、测试区间、数据版本和预测步长。

只有真正实现模型文件持久化、版本签名、加载/卸载、部署和回滚后，才可称为模型注册/部署中心。

## 5.2 数据版本和溯源必须成为一等功能

每次分析和预测至少要能追溯：
- 数据版本：`baseline` 或 `extended`。
- 数据截止月份。
- 数据源文件/快照版本或摘要。
- 新增月份清单。
- 参数版本/参数摘要。
- 预测对象、能源筛选、算法、预测期。
- 训练期、测试期、评估指标。
- 执行时间、执行人、任务编号。

没有证据的来源字段必须留空或显示“未知”，不能自动猜测。

---

# 6. 分阶段 Codex 执行计划

## 阶段 0：只读盘点、基线和回滚准备（不改业务代码）

**目标：** 在任何代码修改之前建立真实基线，确认所有现有入口和数据资产。

### 检查文件
- `README.md`
- `START_HERE_CN.txt`
- `requirements*.txt`
- `start.py`、三个运行脚本
- `backend/*.py`
- `frontend/index.html`、`frontend/app.js`、`frontend/style.css`
- `tests/*.py`
- `docs/*.md`
- `data/raw/`、`结果数据/`、`evidence/`

### Codex 需要产出
新增：
- `docs/改造基线报告.md`
- `docs/现有文件与模块地图.md`
- `docs/API兼容性清单.md`
- `docs/数据资产校验清单.md`

报告必须包含：文件清单、API 路径/方法/权限、SQLite 表结构、前端页面与 DOM ID、所有算法名称和所在代码、采集任务类型、数据版本规则、启动方式、测试结果、当前已知限制。

### 必须执行
```bash
python --version
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

全量测试可能包含 Playwright/采集模拟并耗时较长，不能因为 120 秒未结束就标成失败。若超时，继续等待或分组运行，逐项记录。不要在本阶段联网重新采集真实网站数据。

可做启动冒烟：
```bash
python start.py
```
浏览器检查：
- `http://127.0.0.1:8000/`
- `http://127.0.0.1:8000/docs`
- `http://127.0.0.1:8000/api/health`

### 验收
- 不改动任何现有业务代码和数据文件。
- 能够说明当前系统真实有哪些页面、接口、角色和任务。
- 有可重复的测试基线和 Git 回滚点。

---

## 阶段 1：先把现有前端做成专业后台（不换框架、不动算法）

**目标：** 第一阶段只改善产品外观和交互，保留原生 HTML/CSS/JS 和全部 API。

### 修改文件
- `frontend/index.html`
- `frontend/style.css`
- `frontend/app.js`
- 可新增 `frontend/styles/*.css`、`frontend/js/**/*.js`
- 必要时新增前端浏览器测试，不改后端业务逻辑

### 设计要求
1. 左侧导航固定，支持折叠；当前菜单高亮；小屏幕改为抽屉式导航。
2. 顶部区域统一展示产品名、当前业务页、数据版本、数据截止月份、用户菜单。
3. 页面统一使用浅色企业后台风格：深蓝/灰白/蓝色主色；避免大面积渐变、过多装饰图标和花哨动画。
4. 统一设计 Token：主色、辅助色、成功/警告/错误色、字体、间距、圆角、阴影、边框、层级。
5. 统一组件：按钮、表格、搜索框、下拉框、状态标签、卡片、弹窗、抽屉、分页、Toast、空状态、加载状态和错误状态。
6. 表格支持横向滚动、空状态、加载状态、错误状态、分页（有后端分页才显示真实分页）、排序/筛选（有真实 API 才启用）。
7. 所有按钮点击有真实效果；无后端能力的按钮不得展示为可用。
8. 所有动态文本必须安全转义；不得把未转义的网页文本拼接进 `innerHTML`。
9. 登录过期时统一提示并引导重新登录；权限不足时显示明确提示。
10. 保留现有所有功能区块和 DOM ID；尤其保留 `overview`、`analysis`、`forecast`、`compare`、`datasets`、`updates`、`history`、`users`、`quality`、`authModal`、`historyModal`、`specDialog` 及其被 JS 引用的子元素 ID。

### 首页驾驶舱布局
第一行：样本累计销量、车型数、厂商数、最新月份销量。  
第二行：月度销量趋势、能源类型分布。  
第三行：最新月份 TOP10、数据质量概览。  
第四行：当前数据版本、数据截止月份、最近更新任务、异常提醒。

不得在 API 尚未提供字段时硬编码“更新时间/异常数量”。可以先显示“暂未提供”，并把新增 API 放到阶段 2。

### 验收
- 1440px 桌面、1024px 平板、768px、390px 手机宽度均可用。
- 登录、退出、角色菜单、预测、算法对比、上传、审核、更新、查看历史、导出均可用。
- `tests/test_api.py` 和 `tests/test_delivery.py` 不得因前端改造回归失败。
- 不改变后端 API 和数据结果。

---

## 阶段 2：前端 JavaScript 拆分和统一 API 客户端

**目标：** 不换框架，将 `frontend/app.js` 拆成有职责边界的模块。

### 修改/新增文件
- 保留 `frontend/app.js` 作为初始化入口或兼容入口。
- 新增 `frontend/js/api/client.js`
- 新增 `frontend/js/auth/session.js`
- 新增 `frontend/js/pages/dashboard.js`
- 新增 `frontend/js/pages/market.js`
- 新增 `frontend/js/pages/forecast.js`
- 新增 `frontend/js/pages/experiments.js`
- 新增 `frontend/js/pages/datasets.js`
- 新增 `frontend/js/pages/updates.js`
- 新增 `frontend/js/pages/history.js`
- 新增 `frontend/js/pages/users.js`
- 可新增 `frontend/js/components/` 放通用表格、提示、弹窗和格式化工具。

### 拆分原则
- `api/client.js` 统一处理 `fetch`、`Authorization`、`X-NEV-Version`、JSON 解析、HTTP 错误、下载和请求取消。
- `auth/session.js` 管理当前用户、Token、会话检查、登录/退出和角色能力。
- 各页面模块只处理该页面的 DOM 和业务交互，不允许复制一套 fetch 实现。
- 图表绘制从业务请求中分离，避免一个页面加载失败导致所有页面无法初始化。
- 避免在全局对象上散落状态；定义清晰的状态模块。
- 不得更改现有 API 请求字段和版本请求头。

### 验收
- 页面加载后每个模块只初始化一次。
- API 错误显示可读提示，不吞掉错误。
- 切换 `baseline` / `extended` 后所有相关请求版本一致。
- 登录/退出、Token 过期和不同角色菜单正确。
- 原有所有页面功能不丢失。

---

## 阶段 3：后端拆分第一批——应用入口、配置、数据库和依赖

**目标：** 先拆基础设施，不动采集和算法领域模块。

### 新增文件
- `backend/app.py`
- `backend/core/__init__.py`
- `backend/core/config.py`
- `backend/core/database.py`
- `backend/core/security.py`
- `backend/core/version_context.py`
- `backend/api/__init__.py`
- `backend/api/dependencies.py`

### 修改文件
- `backend/main.py`
- `backend/update_center.py`（仅调整依赖注入/导入，不改任务逻辑）
- `backend/full_api.py`（仅调整依赖注入/导入，不改长任务逻辑）
- `start.py` 仅在兼容性验证需要时调整，优先保持原命令

### 具体要求
1. 把路径、环境变量和配置集中到 `core/config.py`，但环境变量名称保持兼容：`SALES_FILE`、`SPECS_FILE`、`NEV_DB_FILE`。
2. 把 SQLite 连接和初始化从 `main.py` 抽到 `core/database.py`，保留现有表名和字段。
3. 迁移期间不得删除或重建数据库；任何 schema 变化另走迁移阶段。
4. 把密码哈希、Token 摘要、会话检查抽到 `core/security.py`，PBKDF2 参数和现有会话兼容性先保持不变。
5. 把请求级版本上下文抽到 `core/version_context.py`，保留 `X-NEV-Version: extended` 的语义；无该请求头时仍使用 baseline。
6. 角色依赖统一放到 `api/dependencies.py`，权限矩阵不变。
7. 建立 `create_app()`，但 `backend.main:app` 必须继续存在并指向同一个 app 实例。
8. 当前 `update_center.py`、`full_api.py` 通过 `main` 共享路径、数据库和数据版本状态，拆分时必须避免循环导入。先提供明确的 `services`/`core` 依赖，不要靠隐式全局变量传递。
9. 当前应用依赖进程内 `ContextVar`、全局 DataFrame、线程锁和调度线程；在没有替代方案前保持单 worker。

### 验收
```bash
python -m pytest -q
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```
- 原 API 路径和响应结构不变。
- 旧 SQLite 数据库可正常读取。
- 登录、版本切换、采集任务和启动器不受影响。

---

## 阶段 4：后端拆分第二批——市场查询、预测和实验

**目标：** 将 `main.py` 的业务路由和算法实现分离。

### 新增文件
- `backend/api/routers/health.py`
- `backend/api/routers/market.py`
- `backend/api/routers/forecast.py`
- `backend/api/routers/experiments.py`
- `backend/api/routers/reports.py`
- `backend/services/market_service.py`
- `backend/services/quality_service.py`
- `backend/services/forecast_service.py`
- `backend/services/experiment_service.py`
- `backend/services/report_service.py`
- `backend/domain/forecasting/algorithms.py`
- `backend/domain/forecasting/metrics.py`
- `backend/domain/forecasting/validation.py`
- `backend/schemas/market.py`
- `backend/schemas/forecast.py`
- `backend/schemas/experiments.py`

### 需要迁移的当前代码
- 市场：`/api/versions`、`/api/health`、`/api/filters`、`/api/overview`、`/api/monthly`、`/api/top`、`/api/vehicles`、`/api/energy-distribution`、`/api/data-quality`。
- 预测：`fit_forecast()`、`forecast()`、`_series_for_vehicle()`、`time_scope()`、`observation_log()`。
- 算法：`_lag_matrix()`、`_recursive_ml()`、`_predict_named()`、`_metrics()`、`compare_models()`。
- 实验：`save_forecast_run()`、`forecast_runs()`、`publish_forecast_run()`。
- 导出：`export_experiment()`、`experiment_report()`。

### 不能改变的内容
- 当前算法集合、模型参数、随机种子、算法可用性判断。
- 同一车型同一时间切分比较算法的规则。
- MAE、RMSE、MAPE、sMAPE 的计算定义。
- 预测只使用销量序列的现有口径；售价不进入模型拟合。
- 只取末段连续月份；数据末月滞后时禁止未来外推。
- `baseline` 和 `extended` 数据版本隔离。
- 预测结果的“销量是需求近似指标”限制说明。

### Schema 要求
- 新增 Pydantic 请求/响应模型，用于校验输入和规范接口输出。
- 先兼容旧 JSON 字段；不能把现有字段改名或变成嵌套对象而不兼容旧前端。
- 对错误的 horizon、车型、能源类型和实验数据给出一致 HTTP 状态码和错误信息。

### 验收
- 使用相同数据、相同输入调用旧接口和新接口，关键数值一致（浮点指标允许明确的数值容差）。
- 星愿可按当前规则预测；哪吒 U 等末月滞后的车型继续只允许回测。
- 8 种算法对比仍能正确显示成功/失败状态。
- Excel 和 Markdown 导出字段、工作表、时间区间和说明完整。

---

## 阶段 5：后端拆分第三批——认证、数据集、用户和审计

**目标：** 把认证、角色和文件归档做成正式的后台业务模块。

### 新增文件
- `backend/api/routers/auth.py`
- `backend/api/routers/users.py`
- `backend/api/routers/datasets.py`
- `backend/services/auth_service.py`
- `backend/services/dataset_service.py`
- `backend/repositories/user_repository.py`
- `backend/repositories/dataset_repository.py`
- `backend/schemas/auth.py`
- `backend/schemas/datasets.py`

### 当前代码迁移
- `register()`、`login()`、`me()`、`logout()`。
- `current_user()`、`require_roles()`、`require_admin()`、`require_analyst()`。
- `admin_users()`、`update_user()`。
- `list_datasets()`、`upload_dataset()`、`review_dataset()`、`delete_dataset()`。

### 新增业务能力
- 统一的用户列表、角色说明、账号启用/停用状态。
- 登录失败和会话过期的前端提示。
- 操作审计：至少记录用户管理、数据集上传/审核/删除、实验发布/撤回、数据更新任务的操作人、时间、对象、结果。
- 文件详情：文件名、文件类型、大小、上传人、上传时间、行数、审核状态、SHA256 摘要（新增字段需要迁移）。
- 数据集来源/用途说明：上传归档、网页采集、系统基线等分类；不能把“审核通过”等同于“已用于模型”。

### 安全约束
- 后端始终做角色校验；前端隐藏菜单不是权限控制。
- 上传文件名必须使用安全 basename；文件内容大小、扩展名和解析错误必须受控。
- 不得信任客户端传入的角色、上传人、审核人或状态。
- 不得把 Token、密码、Cookie、网站访问凭据写入日志。
- 当前 Token 放在 localStorage 的做法可以在单独安全评估后升级；本阶段不要未经设计就切换 Cookie 认证导致接口和会话失效。

### 验收
- admin/analyst/viewer 权限矩阵和原测试一致。
- 首位注册用户仍按当前规则成为管理员；后续用户默认 viewer。
- 最后一名启用管理员不能被降级或停用。
- 普通上传文件不会覆盖建模源数据。
- 审计记录真实可查，不能是前端拼接假记录。

---

## 阶段 6：数据库迁移、数据版本和审计日志

**目标：** 从启动时临时建表/补列，升级为可追踪、可回滚的增量数据库迁移。

### 新增文件
- `backend/db/migrations/0001_initial_schema.sql`（仅用于新库基线；要与旧库现状一致）
- 后续 `0002_add_audit_log.sql`、`0003_add_dataset_digest.sql` 等按实际字段新增
- `backend/db/migrations/README.md`
- `backend/repositories/experiment_repository.py`
- `backend/repositories/task_repository.py`
- `backend/repositories/snapshot_repository.py`

### 数据库要求
1. 迁移必须幂等并有 schema version 表。
2. 先备份旧 `data/system.db`，再在副本上迁移和验证。
3. 不得 DROP 用户、会话、数据集、实验、快照、任务和配置表。
4. 不得删除或重建已有记录 ID。
5. 现有表：`users`、`sessions`、`datasets`、`forecast_runs`、`ev_snapshots`、`ev_runs`、`ev_config` 及汽车之家参数中心使用的表，必须逐一盘点实际 schema 后再迁移。
6. SQLite 连接应设置合理 `busy_timeout`；是否启用 WAL 要先在独立副本测试任务写入、浏览器读取、备份和恢复行为。
7. 备份必须包括数据库和必要的上传/版本文件；备份恢复要有可验证步骤。
8. `data/system.db`、`data/uploads/`、`data/updates/` 不能加入 Git。

### 新增数据能力
- 操作审计表。
- 数据集摘要/来源元数据。
- 任务执行开始、结束、错误、执行人、进度和结果摘要。
- 实验结果绑定数据版本、参数版本和运行配置。

### 验收
- 从一份旧数据库副本升级后，用户、角色、实验、快照和任务记录数量一致。
- 备份文件可恢复并再次启动系统。
- 迁移中断后可安全重试，不能出现半迁移状态。

---

## 阶段 7：数据资产中心和数据质量中心

**目标：** 把当前分散在数据集、数据更新、历史核验和质量页面中的信息整理成正式数据资产流程。

### 新增/修改文件
- 后端：`backend/api/routers/datasets.py`、`backend/services/dataset_service.py`、`backend/services/quality_service.py`、`backend/schemas/datasets.py`。
- 前端：`frontend/js/pages/datasets.js`、`frontend/js/pages/quality.js`（或 Vue 对应页面）。
- 文档：`docs/数据资产管理说明.md`、更新 `docs/系统设计与接口说明.md`。

### 功能
1. 数据集列表：名称、来源、类型、版本、时间、大小、行数、状态、摘要。
2. 数据集详情：字段列表、编码、样本行数、时间范围、来源说明、质量报告。
3. 数据质量：缺失值、重复键、月份覆盖、车型身份冲突、能源未匹配数量、异常隔离数量。
4. 版本对比：新增、删除、变化、隔离数量和差异摘要。
5. 数据溯源：从图表/预测结果能查看数据版本和来源摘要。
6. 数据导入审批：上传只登记；需要明确的字段映射、质量检查和正式数据源切换审批，不能直接替换基线。

### 重要限制
- “准确率”只有在有独立真值时才能显示；没有真值时展示完整率、匹配率、校验通过率等客观指标。
- 不把历史档案推断成当时实时可得的信息。
- 不把“缺失”填成 0；不把“未匹配”强制归入新能源。
- 不把同名不同编号车型合并。

### 验收
- 每个质量指标都能定位到实际计算逻辑和数据字段。
- 版本差异可追溯且不覆盖原始数据。
- 用户上传的数据不自动进入训练集。

---

## 阶段 8：数据更新任务中心和系统运行监控

**目标：** 把当前管理员页面的任务状态升级为统一的任务管理体验。

### 当前基础文件
- `backend/update_center.py`
- `backend/full_api.py`
- `backend/spec_center.py`
- `backend/oweidata.py`
- `backend/autohome.py`
- `backend/year_capture.py`
- `frontend/app.js` 中更新中心部分（当前以 `const U = '/api/update-center'` 开始）

### 新增/修改文件
- `backend/services/update_service.py`
- `backend/services/scheduler_service.py`
- `backend/repositories/task_repository.py`
- `backend/api/routers/update_center.py`
- `backend/api/routers/history_update.py`
- `backend/schemas/tasks.py`
- `frontend/js/pages/updates.js`
- `docs/任务调度与采集运维说明.md`

### 功能
- 任务列表：任务编号、类型、来源、执行人、创建时间、开始/结束时间、状态、进度、结果摘要。
- 任务详情：阶段、日志、失败原因、重试次数、当前快照、数据影响范围。
- 任务操作：启动、停止、续跑、重试；只允许后端当前支持的操作。
- 定时任务：启用状态、间隔、下一次执行时间、最近一次结果。
- 系统状态：API 健康、SQLite 连接、最近任务、最近错误、当前数据版本。
- 任务失败必须保留上一版有效数据；异常快照隔离；任务状态持久化。

### 禁止
- 不得为了“进度条好看”用前端定时器假造百分比。
- 不得在请求线程中等待长时间爬取。
- 不得在当前单进程任务锁没有升级前启用多 Uvicorn worker。
- 不得降低来源校验、分页校验、整月事务边界、访问间隔或质量门槛。

### 验收
- 手动任务和定时任务不会重叠。
- 停止任务不会破坏上一个有效报告/数据版本。
- 服务重启后，运行中任务能被标记中断或按既有规则续跑。
- 所有进度、状态和日志来自后端任务记录。

---

## 阶段 9：报告中心、实验可复现和算法目录

**目标：** 让预测不止是一次图表，而是可追溯、可复现的分析实验。

### 新增/修改文件
- `backend/services/report_service.py`
- `backend/repositories/experiment_repository.py`
- `backend/schemas/experiments.py`
- `frontend/js/pages/history.js`
- `frontend/js/pages/experiments.js`
- `docs/实验记录和报告说明.md`

### 功能
- 实验列表支持车型、能源类型、算法、用户、时间、数据版本筛选。
- 实验详情展示输入条件、训练区间、测试区间、模型参数、指标、数据版本、执行时间、执行人。
- 报告中心支持 Markdown/Excel 下载和实验详情复查。
- 算法目录显示真实实现的算法、实现文件、依赖、参数、是否可用。
- 实验可按权限查看、发布、撤回；普通用户只能看已发布内容。

### 验收
- 每条实验都能复现其数据版本和时间切分。
- 不能用当前数据版本重新计算后冒充历史原实验结果。
- 指标解释与实际计算一致。
- 模型“最优”只能表述为本次指定测试区间的最优，不可宣传为全局最优。

---

## 阶段 10：Vue 3 + TypeScript 前端迁移（独立大阶段，可在前面稳定后再做）

**目标：** 将原生 JS 后台迁移为标准化企业后台前端，不影响 FastAPI API。

### 新增文件/目录
- `web/package.json`
- `web/vite.config.ts`
- `web/tsconfig.json`
- `web/src/main.ts`
- `web/src/router/`
- `web/src/api/`
- `web/src/layouts/`
- `web/src/components/`
- `web/src/views/`
- `web/src/stores/`
- `web/src/styles/`

### 技术建议
- Vue 3 + TypeScript + Vite。
- Element Plus 作为后台组件库。
- ECharts 用于趋势、排行和预测图表（先对比现有 Canvas 输出，确保数据一致）。
- Pinia 管理登录用户、数据版本和全局筛选。
- Vue Router 管理页面。

### 迁移步骤
1. 先完成 Layout、登录、市场驾驶舱。
2. 再迁移市场分析和数据质量。
3. 再迁移预测和算法实验。
4. 再迁移数据集、任务中心、报告中心。
5. 最后迁移管理员页面。
6. 新旧前端并行验收，全部通过后再切换 FastAPI 静态入口。
7. 保留旧 `frontend/` 至少一个稳定版本周期，不要立刻删除。

### 验收
- API 路径和权限不变。
- 旧版和新版相同筛选下 KPI、图表数据、预测输入输出一致。
- 登录状态、角色权限和版本请求头一致。
- 打包产物可由 FastAPI 正确提供静态资源。
- 不依赖开发服务器才能运行。

---

## 阶段 11：部署、备份、文档和最终验收

**目标：** 形成可交付、可安装、可维护的正式版本。

### 修改文件
- `start.py`
- `run_mac.command`
- `run_mac_linux.sh`
- `run_windows.bat`
- `requirements.txt`
- `requirements-optional.txt`
- `README.md`
- `START_HERE_CN.txt`
- `docs/系统设计与接口说明.md`
- `docs/测试记录.md`
- `docs/答辩演示流程.md`
- `.gitignore`

### 功能
- 环境检查：Python 版本、依赖、数据文件、数据库、端口占用。
- 启动/停止/健康检查命令清楚。
- SQLite 备份与恢复脚本。
- 数据目录、日志目录、上传目录和运行配置说明。
- 开发/演示/本机生产配置分离。
- 日志轮转和错误定位说明。
- 完整 API 文档与权限矩阵。

### 部署边界
- 当前版本默认本机 `127.0.0.1`。若开放到局域网或公网，必须先完成 HTTPS、密钥管理、Cookie/Token 安全、CSRF/CORS、限流、备份、访问控制和运行隔离评估。
- 未完成跨进程任务协调和共享数据版本之前，不得启用多 worker。
- 迁移 PostgreSQL 不是本轮必需项；SQLite 本地单机模式继续保留。

### 最终验收
- 全量测试通过并记录完整日志。
- Mac、Windows 启动流程按文档验证；未实测的平台必须如实标注未实测。
- 关键 API、角色权限、数据版本、预测、算法对比、任务执行、数据导出全链路通过。
- 旧数据库可迁移；备份可恢复。
- 原始文件和证据文件摘要无意外变化。
- 新用户能根据 START_HERE_CN.txt 独立完成启动、注册、登录和基本演示。

---

# 7. API 兼容性清单（不得静默破坏）

## 7.1 市场和质量 API

- `GET /api/versions`
- `GET /api/health`
- `GET /api/filters`
- `GET /api/overview`
- `GET /api/monthly`
- `GET /api/top`
- `GET /api/vehicles`
- `GET /api/energy-distribution`
- `GET /api/data-quality`

## 7.2 预测和实验 API

- `GET /api/forecast`
- `GET /api/compare`
- `POST /api/forecast-runs`
- `GET /api/forecast-runs`
- `PATCH /api/admin/forecast-runs/{run_id}/publish`
- `GET /api/experiment/export.xlsx`
- `GET /api/experiment/report.md`

## 7.3 认证、用户和数据集 API

- `POST /api/auth/register`
- `POST /api/auth/login`
- `GET /api/auth/me`
- `POST /api/auth/logout`
- `GET /api/admin/users`
- `PATCH /api/admin/users/{user_id}`
- `GET /api/datasets`
- `POST /api/datasets/upload`
- `PATCH /api/admin/datasets/{dataset_id}/review`
- `DELETE /api/datasets/{dataset_id}`

## 7.4 数据更新 API

当前 `backend/update_center.py` 和 `backend/full_api.py` 中的所有 `/api/update-center/...` 路由必须完整扫描并加入 `docs/API兼容性清单.md`，至少包括：
- `/api/update-center/summary`
- `/api/update-center/compare.csv`
- `/api/update-center/snapshots/{idx}`
- `/api/update-center/run/{kind}`
- `/api/update-center/stop-sweep`
- `/api/update-center/schedule`
- `/api/update-center/history.csv`
- `/api/update-center/nev-history.csv`
- `/api/update-center/historical-groups.csv`
- `/api/update-center/high-sales.csv`
- `/api/update-center/six-models.csv`
- `/api/update-center/audited-sales.csv`
- `/api/update-center/history` 及其 `/clean`、`/file/{idx}` 等子路由
- `/api/update-center/run/full`、`/api/update-center/run/transfer` 等全量任务路由（以代码实际定义为准）

**要求：** 不能只根据本表手工写死接口列表；Codex 必须扫描实际路由装饰器，核对 OpenAPI `/openapi.json`，并记录每个接口的方法、参数、权限、返回类型和调用页面。

---

# 8. 关键业务规则：严禁破坏的“红线”

1. `baseline` 和 `extended` 是两个分析数据版本；未带 `X-NEV-Version: extended` 时使用 baseline。
2. 教师原始销量工作簿不能被修订结果覆盖。
3. 5 月修订、历史 53 组处理和高值销量修订都必须保留来源证据和原始值。
4. 不能把缺失月份补成 0，也不能把无明确空榜证据的请求失败当作“暂无数据”。
5. 月榜必须以完整月份为校验和入库边界；不完整、分页失败、年份回退、来源异常、排名不连续、重复身份异常时不允许入库。
6. 已有有效数据不能被一次失败采集覆盖。
7. 汽车之家参数必须同时校验车系、配置编号、车型名、厂商和能源身份；身份冲突进入隔离，不得猜测合并。
8. 新能源归类按生效月份和明确证据判断；不确定能源不得强制归入新能源。
9. 同名不同编号的车型不能擅自合并；同月多条排名需要保留原身份。
10. 数据集上传审核只代表归档审核，不代表正式分析源自动切换。
11. viewer 不能运行预测、对比、上传或查看未发布实验；analyst 不能管理用户和执行管理员更新；admin 具备管理权限。
12. 最后一名启用管理员不能被降级或停用。
13. 预测只使用当前已实现的销量序列和算法逻辑；不能把售价字段悄悄加入模型。
14. 数据末月过旧的车系不能外推未来月份，只能按当前规则进行历史回测。
15. 预测报告必须说明销量是需求的近似指标，且样本可能不代表全国总量。
16. 离线 HTML 报告是交付资产；在线 UI 改造不得破坏离线打开能力。
17. `start.py` 默认启动命令和 `uvicorn backend.main:app` 兼容入口必须保留。
18. 任务锁、调度线程、数据版本上下文和全局数据加载的单进程假设不得被忽略。

---

# 9. UI 设计规范（Codex 需要落实到代码）

## 9.1 视觉方向

- 产品名称建议：NEV Intelligence / 新能源汽车市场分析与智能预测平台。
- 默认主题：浅色专业企业后台。
- 左侧导航：深蓝或深灰蓝，当前页面有清晰高亮。
- 内容区：浅灰背景、白色卡片、低对比边框。
- 主色：蓝色；成功/警告/错误色只用于状态，不用于装饰。
- 字体：系统中文字体优先，数字使用易读的等宽/数字对齐样式。
- 图表：颜色含义统一；实际值、预测值、回测值的颜色固定且有图例。

## 9.2 组件状态必须齐全

所有数据页面至少有：
- 初始加载状态。
- 空数据状态（说明为什么为空）。
- 请求失败状态（可重试）。
- 无权限状态。
- 数据过期/数据版本提示。
- 操作成功/失败反馈。
- 危险操作二次确认。

## 9.3 专业细节

- 统一页面标题、副标题、面包屑和操作区。
- 表格列名清晰，数字右对齐，时间统一格式。
- 状态标签颜色有语义且一致。
- 弹窗用于短操作；详情用抽屉或独立页面。
- 长任务在独立任务详情查看，不在按钮旁堆大量日志。
- 重要数据必须显示单位，例如“辆”“个月”“条”“%”。
- 不允许把未知值显示为 0；统一显示“—”或“未采集”。
- 不能用图表动画掩盖数据加载失败。

---

# 10. 每阶段通用测试和质量门槛

## 10.1 后端

- `python -m pytest -q`
- `python -m compileall backend`
- 启动后检查 `/api/health`、`/docs`、`/openapi.json`
- 检查所有 API 的 HTTP 方法、权限和响应结构。
- 检查 SQLite 迁移前后数据数量和关键摘要。
- 检查错误输入、未登录、权限不足、Token 过期、文件异常、重复任务、任务中断。

## 10.2 前端

- Chrome/Edge 当前版本。
- 1440、1024、768、390 像素宽度。
- 所有菜单、筛选、按钮、表格、弹窗、导出、登录和退出。
- 浏览器控制台无未处理异常。
- Network 中 API 请求路径、请求头和返回状态正确。
- 不得只凭截图判断“功能完成”。

## 10.3 数据保护

每次阶段开始前和结束后，对以下内容生成 SHA256 清单并比较：
- `data/raw/**`
- `结果数据/**`
- `evidence/**`
- 根目录离线 HTML 报告

除非用户明确批准重新生成，否则摘要变化必须解释并回滚。

## 10.4 代码质量

- 新增函数有明确类型标注。
- API 使用 Pydantic schema，不继续无限增加裸 `dict` 入参。
- Service 不直接依赖 FastAPI Request/Response。
- Repository 负责数据库访问，不负责业务规则。
- Router 负责 HTTP 入参、权限和响应，不直接堆复杂业务逻辑。
- 错误日志带 request_id，但不记录密码、Token、Cookie 或个人敏感信息。
- 新增依赖必须说明用途、版本范围和维护成本。

---

# 11. Codex 每阶段开工提示词模板

每次只把下面模板和对应阶段编号发给 Codex。不要让 Codex“一次性执行整份任务书”。

```text
你现在要改造 nev-demand-system 项目。请先完整阅读项目根目录的《NEV_Codex_逐文件逐阶段改造任务书.md》。

本次只执行：阶段【填写阶段编号和名称】。

严格遵守任务书第 0 章的最高级指令、第 2 章的数据保护清单、第 8 章的业务红线和本阶段的文件范围。

执行步骤：
1. 先检查 git status、当前分支和项目文件；不要覆盖用户已有修改。
2. 阅读本阶段涉及的全部源文件和测试。
3. 先输出本阶段实施计划、将修改/新增的文件清单、潜在风险和回滚方案；暂时不要写代码。
4. 我确认计划后再实施。
5. 实施时小步修改，不做全量重写，不顺手格式化无关文件，不删除旧逻辑。
6. 完成后执行本阶段规定的测试和全量回归；记录真实结果。
7. 对比受保护数据目录 SHA256，确认没有非预期变化。
8. 输出修改文件清单、接口变化、数据库变化、测试结果、未完成事项和回滚方法。
9. 本阶段完成后立即停止，不要自动进入下一阶段。

禁止：伪造数据、静态假页面、模拟进度、擅自修改算法/数据口径、删除证据、重置数据库、启用多 worker、跳过测试。
```

---

# 12. 推荐实际执行顺序

建议按以下顺序，不建议跳步：

1. 阶段 0：基线盘点。
2. 阶段 1：前端视觉和交互升级，先让系统外观专业起来。
3. 阶段 2：前端 JS 模块化。
4. 阶段 3：后端基础设施拆分。
5. 阶段 4：市场、预测和实验模块拆分。
6. 阶段 5：认证、数据集、用户和审计。
7. 阶段 6：数据库迁移机制。
8. 阶段 7：数据资产和质量中心。
9. 阶段 8：任务中心和系统监控。
10. 阶段 9：报告中心和算法目录。
11. 阶段 10：Vue 3 前端迁移（可在现有前端已足够稳定后执行）。
12. 阶段 11：部署、备份和最终验收。

**如果时间有限，优先完成阶段 0、1、2、3、4、5、8。** 这些阶段能显著改善系统外观、代码结构和可维护性，又不会为了追求架构复杂度而过度开发。

---

# 13. 交付完成定义

只有同时满足以下条件，才可以称为“正式系统改造完成”：

- 用户打开系统看到统一、专业、响应式的管理后台，而不是多个风格不同的页面。
- 市场、预测、实验、数据、任务、报告、质量、用户管理各模块边界清楚。
- 所有按钮都有真实业务逻辑和后端接口支撑。
- 用户、角色和接口权限由后端强制执行。
- 预测实验能追溯数据版本、参数、时间切分、算法和指标。
- 数据来源、历史核验、版本差异和质量异常能追溯。
- 采集任务有持久化状态、真实日志、异常隔离和安全续跑。
- 数据库有可追踪的迁移和可验证的备份恢复流程。
- 所有原始数据、正式结果、核验凭据和历史报告完整保留。
- 原有 API 和启动方式在迁移期保持兼容。
- 全量自动化测试通过；未覆盖的平台和外部网站可用性如实说明。
- README、快速启动、系统设计、API、测试和演示文档与实际系统一致。

**最终产品定位：新能源汽车市场分析与智能预测管理平台（NEV Intelligence）。**
