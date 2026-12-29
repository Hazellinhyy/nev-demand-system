# 当前系统架构与运行边界

新能源汽车市场需求预测系统分析与设计 · Phase 0 · 2026-12-28 · `28905c0`

## 1. 部署单元

当前应用是单进程模块化单体。浏览器使用 Vue 3 单页应用，同一 FastAPI 进程提供页面、API、预测与任务调度。**重建市场数据需要仓库文件和运行库两部分**。SQLite 保存增量、档案及应用状态，市场口径在 Python 中生成。只复制数据库会漏掉基础销量、配置、历史证据、前端及报告字体等依赖。

```mermaid
flowchart TB
    B["浏览器 · Vue 3 / Pinia / Hash 路由"]
    C["start.py → backend.cli · 环境、检查、实例锁"]
    A["Uvicorn 单 worker → backend.main:app"]
    W["web/dist · HTML、清单、JS、CSS"]
    R["请求编号、版本上下文、路由、Pydantic、权限依赖"]
    S["市场 / 质量 / 预测 / 实验 / 报告 / 用户 / 数据服务"]
    T["调度线程 → 更新任务与采集校验"]
    F["data/raw、data/research、evidence、离线月包"]
    D[("SQLite · 快照、配置、任务、账号、实验、审计")]
    M["MarketSnapshot · 基准版与发布版"]
    P["时序算法、专题研究、库存计算"]
    C --> A
    B <-->|"同源 HTTP"| A
    A --> W
    A --> R --> S
    A --> T
    S --> T
    T --> D
    T --> F
    F --> M
    D --> M
    S <--> D
    M --> S
    S --> P
```

箭头表示主要数据流或调用关系。图中省略仓储层及外站，采集取证路径见第 3 节。详细路由与权限见 [API 清单](API_INVENTORY.md)，实体和关系见 [数据库字典](DATABASE_DICTIONARY.md)。

| 入口与配置 | 源码实际行为 | 运维影响 |
|---|---|---|
| `start.py`、三个 `run_*` 启动脚本 | 管理项目内 .venv，Python ≥3.10。start 在缺依赖时安装，install 也尝试可选 XGBoost。其他运维命令只检查 | 部署前先准备依赖、LFS 实体、浏览器和构建包。纯浏览不需在目标机安装 Node |
| `backend/core/config.py` | local → 8000 / data，dev → 8001 / data/runtime/dev，demo → 8002 / data/runtime/demo，默认库名 system.db | 端口和路径可分别覆盖。切端口本身不会切库。dev、demo 默认仍读同一批随包原件 |
| 显式 `--profile showcase` | 默认 8003。启动器清理外部数据路径覆盖，建专用临时库和三角色样例账号。仅支持 start、health、stop，控制锁按端口存放 | 正常退出移除本次临时数据。不得用作长期实验台账。持久库另走 init-admin，禁止混用公开演示凭据 |
| `backend/cli.py` | 127.0.0.1、workers=1、进程文件锁、停服信号。check 验资产、路径、库、管理员状态和端口，health 通过回环读健康接口 | check 需空闲端口。已在运行时使用同环境的 health。健康检查只看状态和销量行数，不验证所有业务和实际实例身份 |
| `backend/app.py`、`core/web_build.py` | 根路径、/web/、/web/index.html 提供入口，/web 挂载静态目录。启动检查 Vite 清单和依赖资源。FastAPI 自报版本 6.0.0 | 开发时 Vite 代理 /api 到 8000。生产交付使用已跟踪的 web/dist。API 版本号不能唯一识别代码提交 |

## 2. 代码分层

| 目录（相对仓库根） | 角色与关键接口 |
|---|---|
| `web/src/main.ts`、`layouts/Shell.vue`、`router/index.ts`、`stores/session.ts` | Pinia 恢复会话后挂载路由。两个工作区共用外壳、抽屉和会话。能源筛选显示于总览、分析、预测和比较，版本选择按页面开放。14 个业务路由分配给 12 个页面组件 |
| `web/src/api/`、`composables/`、`components/`、`styles/app.css` | 相对路径请求、下载、错误处理和页面状态。33 个通用或业务组件，4 个组合函数。图表用 SVG 和表格，样式含全局变量及局部样式 |
| `backend/main.py`、`app.py`、`api/`、`schemas/` | 工厂装配 14 个业务路由模块，80 个方法与路径组合。校验参数并注入会话和角色，部分接口仍接收 dict 或直接返回文件 |
| `backend/services/` | 市场读模型、版本装配、质量与能源试算、数据集、用户、实验复算、报告、采集调度等。事务及跨表业务主要在这里组织 |
| `backend/domain/` | 销量修订、能源时间线、质量规则、市场统计、时序预测、研究档案与库存计算。部分规则直接读取固定证据，拆分测试需保留文件依赖 |
| `backend/repositories/`、`core/`、`db/` | 参数化 SQLite 读写、附件、配置、会话、请求版本、并发合并、迁移与备份。部分服务也直接操作连接和事务 |
| `backend/collection/`、`verification/`、`scripts/{capture,audit,build}/` | 前两者供服务或脚本调用。脚本用于采集、离线核对、归档构建与实验复现。不能把脚本可达能力都列作线上菜单 |
| `打开即看.html`、`reports/`、`结果数据/` | 独立的历史交付入口、5 份 HTML、7 个结果文件。与运行中服务没有自动同步 |

项目中有 120 个后端 Python 文件、8 个 SQL 迁移和 32 个脚本目录 Python 文件，计入包初始化文件。`tests/test_architecture.py` 用 AST 检查依赖方向与循环，覆盖函数内导入。路由不得直接依赖仓储、迁移、数据库模块或 sqlite3。维护现有边界即可，无需为八个业务模块拆成八个服务。

## 3. 从来源到市场发布

| 路径 | 输入、处理与保存 | 关键边界 |
|---|---|---|
| 基础销量 | `verification/audit.py::history_rows` 从工作簿汇总表提取有月表的行。依次经 `may_reconcile.repair_history`、`history_clean.execute`、`high_sales.apply`。与配置和历史能源证据合成基准视图 | 校验内置摘要及指定月份的输入输出。用普通自定义文件时走另一条读取分支，不可沿用内置历史核验背书 |
| 在线月榜 | `collection/oweidata.py` 用 Playwright 读取鸥维 carall。保存月份、排名、分页、请求及整表摘要，新格式还保留可见单元格。采集脚本为 `scripts/capture/sales_month.py` | `verification/audit.py::check_source` 复算。旧快照只有行与分页摘要时证据强度较低。访问限制、月份回退和未完成采集按失败或空榜处理 |
| 离线月包 | `collection/sales_package.py` 解包、校验和暂存，`services/offline_sales.py` 扫描本地收件箱与可选只读外部目录。网页暂存先提交审计，启动时核实凭据并恢复 | 原始 JSON 与可入库月包用途不同。摘要用于发现变化，来源可信度还依赖采集设备及交付过程。仅由可信目录接入 |
| 销量入库 | `update_worker.init_update_db` 首次装载随包快照。`sales_publication.verdict/ingest_months` 核对重叠月、来源、重复、结束月份及连续性。SQLite 保存原快照与审核结论 | 2026-05 用作对照，发布顺序从 2026-06 开始。固定历史修正限定原件。未发布月份不能填零。异常保留证据并隔离 |
| 汽车之家在售资料 | `collection/autohome.py` 目录及在售页 → `spec_service` 按车系核页、字段映射、同款及冲突检查 → ah_catalog、ah_pages、ah_active | 主表同款跳过，新增候选须身份唯一且现有厂商、动力一致。页面可能部分入库。ah_active 保持当前有效记录，历史回看需要页快照 |
| 历史全目录与配置 | `brand_index.py`、`full_catalog.py`、`year_capture.py`、`read_configs.py` 处理目录、年款和配置，`vault_reader.py` 整理历史包。`history_service` 管理隔离工作目录、质量门槛、报告和在售转入 | 新核验报告与转入在售配置分开。历史档案需固定版本，只有相符的证据可支持修订。原始教师配置文件不在仓库 |
| 研究资料 | `research_assets.py` 校验五份工作簿、补证清单及审核过的档案。`research_collection.py` 限定行业、装车量、结构月报 URL 与 HTML 类型，禁止重定向，设体积与超时上限 | 补证有独立版本。工作簿实绩、历史预测列、市场销量及行业口径分开，保留冲突。无依据不得补写政策或宏观特征 |
| 文件上传 | `dataset_service.upload_dataset_file` 接受 CSV/XLSX，限制非空且 ≤50 MiB，摘要、样本或模板校验、存档及审计 | 普通上传独立归档，经审核的特定研究模板可供专题选择。通用上传不会替换市场基线。月包导入另走专用流程 |

### 运行时版本

1. 导入 `market_service.py` 时读取基准文件并检查摘要。ASGI lifespan 初始化迁移、装载快照与配置、刷新市场视图、按凭据恢复暂存月包并启动调度。执行锁空闲时将遗留的运行中任务标记为中断，符合条件的任务可另行重试或续跑。最后一个应用退出时停止共享调度线程。
2. `sales_publication.reload_view` 在一个读事务里取得已发布月榜和有效配置，在发布锁下生成新对象。`MarketSnapshot` 封装 DataFrame、口径、来源、原因、截止月和摘要。对象按约定只读，发布时替换引用。数据库提交与内存刷新分两步，刷新失败有单独错误提示和恢复路径。
3. `version_digest` 涵盖版本键、销量与配置原件摘要、有效配置数与指纹、月快照摘要和实际分析表内容。品牌映射单独读取随包 `catalogue.json`，算法代码、可用时点和全部业务规则没有独立纳入这一摘要。重现实验需要另记提交、依赖和规则版本。
4. Vue 默认发送 `X-NEV-Version: extended`，裸 API 省略请求头会取 `baseline`。中间件用 ContextVar 隔离请求，拒绝重复或非法值。部分跨请求详情、导出、归档要求摘要或允许传入摘要，失配返回 409。版本键相同不保证两次读取内容未变。
5. `market_analysis` 的快照缓存最多两版，每版六组条件。相同并发计算经 singleflight 合并。排名、搜索和导出共享统计范围。进程内对象、调度锁与比较结果签名均依赖单进程，不应直接增加 Uvicorn worker。

## 4. 预测、归档与管理

- **预测与比较。** 先锁定市场视图、能源范围与身份，截取末段连续月份。单车、同窗比较、滚动推荐、车群实验、研究工作簿采用不同评估协议。详见 [实验基线](EXPERIMENT_BASELINE.md)。训练在请求内执行，采集任务表没有承担模型训练状态管理。
- **保存与复核。** 单车报告由服务端重算。完整比较保存时核对与用户绑定的计算结果、输入及摘要。为兼容旧客户端，仍可保存仅含指标的摘要，须与完整实验分开。实验保存和审计同事务。原样本重跑写新档案、关联父实验，使用当前实现及依赖。后到实绩核对按原厂商、车系、能源及训练末月检查，只对匹配月计分。库存试算按归档预测和用户输入计算，不产生订单。
- **访问控制。** PBKDF2-HMAC-SHA256、独立盐、240,000 次迭代。Bearer 会话库内保存摘要、有效期 12 小时。浏览器令牌在 localStorage，市场版本和能源在 sessionStorage。注销、首次改密和权限变化有请求取消或身份重验。主要写操作取得写锁后重查会话、角色与账号版本。持久日志、会话及备份须按本机敏感资料管理。
- **异常与审计。** 服务端生成请求编号，响应带 X-Request-ID，API 禁止缓存，4xx/5xx 记路由模板与编号，数据库锁冲突按 503 处理。启动器经 RotatingFileHandler 写 server.log，单文件 5 MiB，保留 5 份轮转。用户、资产、实验发布等操作进入 audit_logs，任务终态及错误进任务记录。登录时刻由账号记录维护，未形成每次认证与下载的完整业务审计。
- **任务。** 调度每 60 秒检查一次，计划周期 24–8,760 小时，支持自动、联网或离线。收件变化可提前触发。统一入口登记 verify、next、offline、both、specs、catalog、sweep、full、transfer，研究补证另有入口。保存参数、进度和父任务，按类型支持重试、续跑或停止。脱离进程没有常驻调度。

## 5. 一致性和恢复边界

`core/database.py` 每连接开启外键，繁忙等待 5 秒，上下文负责提交、回滚及关闭。迁移按编号逐个事务执行，登记 checksum。当前实现遇到已登记编号会跳过，不能靠启动过程发现旧迁移文件漂移。新增表应追加迁移并核对旧编号摘要。

`backend/db/migrator.py` 通过 SQLite backup 生成一致性副本，连同 uploads、updates、research 清单和摘要核验后发布备份目录。verify 检查备份，drill 在临时目录恢复并迁移，正式 restore 需明确 --apply。运行包、原件、证据、字体和代码版本须另存。Phase 0 未对日常库或演示库执行恢复。后续结构变化先在独立副本演练，再安排停机与回退。

**优先改造点**为稳定实体与可追溯清洗记录、按当时可获得资料构造的特征、独立外层评估，以及覆盖全部业务输出的报告契约。建议保留当前启动、快照、角色、调度和离线能力。分期标准见 [升级路线](UPGRADE_ROADMAP.md)。
