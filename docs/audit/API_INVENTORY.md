# 接口、权限与前端调用审计

2026-12-28 · Phase 0 · `verification/nev-graduation-20261226` · `28905c0`

## 结论和证据范围

**14 个业务路由模块，77 个业务路径，80 个操作。** 按 HTTP 方法与路径模板组合统计，GET 56、POST 19、PATCH 4、DELETE 1。重复路径来自 `/api/admin/users`、`/api/forecast-runs` 和 `/api/datasets/{dataset_id}` 的不同方法。FastAPI 0.168.4 运行时生成的 OpenAPI 与注册操作集合相同，未发现未收录的 `/api/` 操作。

本次逐个核对 [路由注册表](../../backend/api/routers/__init__.py)、[应用工厂](../../backend/app.py)、[鉴权依赖](../../backend/api/dependencies.py)、[请求模型](../../backend/schemas/) 和 [Vue 源码](../../web/src/)，对照已有 [API 兼容性清单](../API兼容性清单.md)。**75 个操作能定位到 Vue 调用点**，含按选项拼接的下载路径和条件可见操作。其余 5 个为 1 个健康检查和 4 个保留的市场查询。源码存在调用点不保证每个分支均已实际发出请求。权限探测与功能验收分开统计。

### 后端权限层次

| 标记 | 路由依赖 | 操作数 | 适用条件 |
|---|---|---:|---|
| 公开 | 不强制校验会话 | 16 | 含注册、登录及可选令牌注销 |
| 会话 | `session_user` | 2 | 启用账号、会话有效，允许首次改密前查看本人和修改密码 |
| 登录 | `current_user` | 6 | 满足会话条件且无需强制改密的三种角色 |
| 分析 | `require_analyst` | 22 | 已满足登录条件的 analyst 或 admin |
| 管理 | `require_admin` | 34 | 已满足登录条件的 admin |

现有兼容性清单把会话和登录两类合记为 8。本表按最小必要依赖细分。管理员可执行全部 80 项，分析员可执行 46 项，普通用户可执行 24 项，均须满足具体对象、版本、状态和样本条件。下列记录授权尤为重要。

- [报告仓库](../../backend/repositories/experiment_repository.py) 在查询、计数和分页前限制范围。viewer 仅能访问已发布报告，analyst 仅能访问本人记录，admin 访问全部。分析员无法读取其他人发布的报告。详情和文件下载共用 `experiment_detail`，越权或不存在返回 404，完整性异常返回 409。普通用户详情通过 `report_for_user` 筛选业务字段，下载时另按角色控制复现附表。
- [数据资产服务](../../backend/services/dataset_service.py) 限制分析员仅见本人上传或已审核通过的档案。未公开的他人档案详情返回 403。审核与删除均限管理员。普通上传归档不替换市场主表，符合模板并通过审核的资料可进入专题研究选择范围。
- [会话实现](../../backend/core/security.py) 使用独立盐和 240,000 次 PBKDF2-HMAC-SHA256，令牌在库中存 SHA-256 摘要，会话默认 12 小时。[账号服务](../../backend/services/auth_service.py) 将自注册角色固定为 viewer，本地初始化首位管理员，管理员代建账号强制首改。[账号仓库](../../backend/repositories/user_repository.py) 在角色变化时递增账号版本，保留启用账号的会话，后续请求按新角色校验。停用和改密删除该账号全部会话，注销仅撤销当前令牌。账号编辑防止自降级、自停用及移除最后一名启用管理员。关键写入取得写锁后通过 `check_write_access` 或 `recheck_session` 复核身份和账号版本。
- 审计落表覆盖账号变更、资产归档与审核、保存或重跑、发布与撤回、调度修改、月包暂存和研究补采等。登录成功更新 `last_login_at`，代码未将每次登录成败、注销、查询或下载写成 `audit_logs` 事件。请求日志记录错误状态、模板路径与请求编号，任务错误另见 `ev_runs`。三者覆盖范围不同。

### 页面、会话与版本

- `GET /`、`GET /web/`、`GET /web/index.html` 共用 Vue 入口，均设置 `include_in_schema=False`。`/web` 还挂载静态目录。框架另提供 `/openapi.json`、`/docs`、`/docs/oauth2-redirect`、`/redoc`。以上均公开，不计入 80 个业务操作。
- [Vue Hash 路由](../../web/src/router/index.ts) 共 13 个导航项，另有车型详情，合计 14 条业务页面路由、12 个页面组件。公开 `#/`、`#/analysis`、`#/quality`、`#/vehicle`。登录 `#/reports`。分析 `#/forecast`、`#/compare`、`#/research`、`#/datasets`。管理 `#/versions`、`#/governance`、`#/history`、`#/updates`、`#/users`。`#/overview`、`#/admin` 分别重定向到首页、数据版本页，未知路由回首页。登录与改密使用弹窗。
- [统一请求封装](../../web/src/api/index.ts) 限制本地 `/api/` 前缀，按需发送 `Authorization: Bearer <token>`，使用 localStorage 令牌和 sessionStorage 版本，切换身份时取消旧请求。401 或身份查询 403 触发失效处理，其他 403 触发权限刷新。API 响应设置 `Cache-Control: private, no-store` 及 `X-Request-ID`。数据库忙返回 503 与 `Retry-After: 3`。常见 400 代表业务输入无效，409 代表冲突，422 代表校验失败。
- [版本中间件](../../backend/core/version_context.py) 用 ContextVar 隔离请求，`X-NEV-Version` 只能给一个 `baseline` 或 `extended`，省略默认为基准版。Vue 首次默认最新发布版和新能源汽车，市场服务直接调用省略 `energy_type` 时为全部能源。复现实验要显式传两项并记录摘要，不能仅按截止月比对。专题 `release_id`、历史实验快照和固定研究档案各有独立来源。

## 逐项清单

每行对应一个操作。路径大括号中的变量必填，普通数据库编号范围 1 至 2⁶³−1，历史核验文件下标另列。其他字段默认查询参数，`!` 表示必填，`体` 表示 JSON 请求体，`表单` 表示 multipart/form-data。摘要通常为 64 位小写十六进制。调用点使用 `web/src` 下的页面名、组件名或模块名，省略扩展名。未标文件类型时为 JSON。

### 健康、市场与质量 · 16 项

对应 `routers/health.py`、`routers/market.py`。市场筛选组 M 包含 `start,end,energy_type,maker,vehicle`，月份为 YYYY-MM。排行组 R 包含 `dim,version_digest,q,sort,order`，默认按累计销量降序，榜内关键词不改变份额分母。销量是需求的代理观测量，不能据此直接推出未满足需求。

| 方法 | 路径 | 权限 | 参数与作用 | 前端调用点或用途 |
|---|---|---|---|---|
| GET | `/api/health` | 公开 | 无，当前样本行数、配置数、月份数与状态 | `backend/cli.py` 启动探测，Vue 无调用 |
| GET | `/api/versions` | 公开 | 无，两版截止月、摘要与配置修订号 | stores/session |
| GET | `/api/filters` | 公开 | 无，当前版能源、厂商、月份和摘要 | stores/session |
| GET | `/api/overview` | 公开 | energy_type，概览及匹配率 | 兼容，Vue 无调用 |
| GET | `/api/monthly` | 公开 | energy_type，月销量序列 | 兼容，Vue 无调用 |
| GET | `/api/top` | 公开 | month,energy_type,limit=10（1–50），指定月排行 | 兼容，Vue 无调用 |
| GET | `/api/energy-distribution` | 公开 | 无，能源结构 | 兼容，Vue 无调用 |
| GET | `/api/vehicles` | 公开 | q,energy_type,limit=100（1–500）,start,end,maker，候选车系、标识与歧义 | ScopeBar、api/market |
| GET | `/api/market/overview` | 公开 | M，总量、趋势、能源、车系与厂商榜、元数据 | useMarket → Overview、Analysis |
| GET | `/api/market/vehicle` | 公开 | vehicle!,maker,energy_type,variant,vehicle_id,start,end,version_digest，详情、排名和份额 | Vehicle |
| GET | `/api/market/ranking` | 公开 | M、R、page=1,page_size=10（≤100），dim 为 vehicle、maker 或 brand | Analysis |
| GET | `/api/market/export.csv` | 公开 | M、R，全量匹配 CSV，dim 另可取 monthly、energy | Analysis |
| GET | `/api/data-quality` | 公开 | 无，覆盖、缺失、连续性、异常、可用性和来源摘要 | Quality |
| GET | `/api/data-quality/issues` | 分析 | version_digest!,kind,month,maker,q,page,page_size，9 类质量问题明细 | QualityIssues |
| GET | `/api/data-quality/energy-review` | 分析 | version_digest!,review_digest,start,end,q,kind,gap,sort,order,page,page_size,fmt，补证试算支持 json、records.csv、monthly.csv | EnergyReview |
| GET | `/api/admin/data-versions` | 管理 | 无，版本差异、入库核验、任务与治理批次 | DataManagement |

### 认证、用户与审计 · 9 项

对应 `routers/auth.py`、`routers/users.py`。账号列表的 total 为匹配总数，审计列表的 total 为本页条数，matched_total 才是匹配总数。

| 方法 | 路径 | 权限 | 参数与作用 | 前端调用点 |
|---|---|---|---|---|
| POST | `/api/auth/register` | 公开 | 体 username!,password!，创建普通账号 | Auth |
| POST | `/api/auth/login` | 公开 | 体 username!,password!，返回令牌、到期时间和身份 | stores/session |
| GET | `/api/auth/me` | 会话 | 无，当前身份与首改标志 | stores/session |
| POST | `/api/auth/change-password` | 会话 | 体 current_password!,new_password!，改密并注销 | stores/session |
| POST | `/api/auth/logout` | 公开 | 可选 Authorization，撤销对应会话 | stores/session |
| GET | `/api/admin/users` | 管理 | q,role,is_active,page,page_size，账号、角色说明与汇总 | Users |
| POST | `/api/admin/users` | 管理 | 体 username!,password!,role=viewer，代建账号 | Users |
| PATCH | `/api/admin/users/{user_id}` | 管理 | 体 role、is_active 至少一项，可带 version 检查并发 | Users |
| GET | `/api/admin/audit-logs` | 管理 | actor,target,target_id,action,result,start,end,page,page_size,limit=100，查询审计事件 | AuditTrail |

### 预测、实验和报告 · 20 项

对应 `routers/forecast.py`、`routers/recommendation.py`、`routers/experiments.py`、`routers/reports.py`。预测组 P 为 `vehicle!,energy_type,horizon=6`。通常允许 1–12 个月，Vue 表单、推荐和单车归档采用 1、3、6、12 个月。比较导出与已存单车导出用途不同。

| 方法 | 路径 | 权限 | 参数与作用 | 前端调用点 |
|---|---|---|---|---|
| GET | `/api/algorithms` | 登录 | 无，算法目录、预设、依赖与可用性 | Forecast、Reports |
| GET | `/api/forecast/history` | 分析 | vehicle!,energy_type，末段连续月历史和时效，不拟合 | useForecastVehicle、Vehicle |
| GET | `/api/forecast` | 分析 | P、algorithm=auto，历史、点预测和可得的留出误差 | Forecast、Vehicle |
| GET | `/api/forecast/recommendation` | 分析 | P，限定四档周期，滚动评选与留出检验 | Recommendation |
| GET | `/api/forecast/recommendation/windows` | 分析 | study=rolling 或 peer，读取固定历史窗口档案 | RollingStudy、PeerStudy |
| GET | `/api/forecast/recommendation/study` | 分析 | 无，读取固定跨车系配对研究档案 | RecommendationStudy |
| POST | `/api/forecast/reports` | 分析 | 体 vehicle!,energy_type,algorithm,horizon!,expected_digest!，服务端重算单车结果并保存 | Forecast |
| GET | `/api/compare` | 分析 | P，同样本候选误差、输入摘要和临时 snapshot_token | Compare |
| GET | `/api/experiment/export.xlsx` | 分析 | P、version_digest，重新计算多模型比较，Excel | Forecast、Compare |
| GET | `/api/experiment/report.md` | 分析 | P、version_digest，重新计算多模型比较，Markdown | Forecast、Compare |
| POST | `/api/forecast-runs` | 分析 | 体 comparison（含临时校验标记），兼容 vehicle!,energy_type,horizon,algorithm,metrics 摘要提交 | Compare |
| GET | `/api/forecast-runs` | 登录 | vehicle,energy_type,algorithm,username,date_from,date_to,version,kind,compact,page,page_size（≤200），报告列表 | Reports、useReportList、ResearchMetrics |
| GET | `/api/forecast-runs/{run_id}` | 登录 | 归档详情、父子关系、复算资格 | Reports |
| POST | `/api/forecast-runs/{run_id}/rerun` | 分析 | 无请求体，用冻结输入重跑后另存子记录 | Reports |
| PATCH | `/api/admin/forecast-runs/{run_id}/publish` | 管理 | 体 published 布尔型，省略字段默认 true，false 撤回 | Reports |
| GET | `/api/forecast-runs/{run_id}/outcomes` | 分析 | 当前市场版实绩与原单车预测核对，缺测留空 | ForecastOutcomes |
| POST | `/api/forecast-runs/{run_id}/inventory-plan` | 分析 | 体 InventoryRequest，format=json 或 xlsx，导出需回传 plan_digest | InventoryPlan、api/inventory |
| GET | `/api/forecast-runs/{run_id}/export.xlsx` | 登录 | 读取归档生成 Excel，内容按角色和报告类型区分 | Reports、Compare |
| GET | `/api/forecast-runs/{run_id}/report.md` | 登录 | 读取归档生成 Markdown | Reports、Compare |
| GET | `/api/forecast-runs/{run_id}/report.pdf` | 登录 | 仅完整 single 单车预测支持 PDF，其余返回 409 | Reports |

`InventoryRequest` 要求 expected_digest、opening_month、opening_stock、target_stock、lead_months 与连续 1–12 个月的 months，每月含 month、incoming 和可选 demand。若有月需求未填，需给 share_percent。按原报告及提交条件试算，经营数据不持久化。报告 kind 分 single、compare、rolling、battery。列表日期按北京时间过滤。指标依据、选模和独立检验的差异见[实验基线](EXPERIMENT_BASELINE.md)。

### 数据资产与专题 · 11 项

对应 `routers/datasets.py`、`routers/research.py`、`routers/research_comparison.py`。专题参数组 S 含 `book!,release_id,expected_digest,expected_supplement,save=false`，book 为模板档案摘要。计算和保存共用入口，save 为 true 时返回报告编号。

| 方法 | 路径 | 权限 | 参数与作用 | 前端调用点 |
|---|---|---|---|---|
| GET | `/api/datasets` | 分析 | 无，系统资产、上传清单和用途 | Datasets |
| GET | `/api/datasets/{dataset_id}` | 分析 | 档案登记信息、校验与质量情况 | Datasets |
| POST | `/api/datasets/upload` | 分析 | 表单 file!，CSV 或 XLSX，≤50 MiB，独立归档 | Datasets |
| PATCH | `/api/admin/datasets/{dataset_id}/review` | 管理 | 体 decision!（兼容 action），approve 或 reject，expected_reviewed_at 选填 | Datasets |
| DELETE | `/api/datasets/{dataset_id}` | 管理 | expected_reviewed_at，可显式传空串表示尚未审核，返回删除编号及待清理状态 | Datasets |
| GET | `/api/research/overview` | 分析 | release_id，研究档案、核对、可选批次与补证摘要 | Research |
| POST | `/api/research/rolling` | 分析 | 体 S、gate=0.25，单车两阶段滚动实验 | Research |
| POST | `/api/research/battery` | 分析 | 体 S、information_date,cutoff,horizon=6（1–12）,method=3（0–3）,change=0（−100 至 200），电池需求 | Research |
| POST | `/api/research/comparison` | 分析 | 体 books!（2–4 个档案）,release_id,horizon=6（1、3、6）,gate,change_pct，配对消融和情景 | ResearchComparison |
| POST | `/api/research/sync` | 管理 | 无请求体，核验并归档内置补证包 | Research |
| POST | `/api/research/collect` | 管理 | 体 domain!（industry、battery、structure）,month!,url!,base_id，指定来源补采并建立批次 | Research |

### 采集、调度、核验和下载 · 24 项

对应 `routers/update_center.py`、`routers/history_update.py`、`routers/autohome.py`。动态 kind 按一个操作统计。可用值由 [任务参数校验](../../backend/schemas/tasks.py) 定义，含 verify、offline、next、both、specs、catalog、sweep、full、transfer。研究资料同步和补采有独立入口。

| 方法 | 路径 | 权限 | 参数与作用 | 前端调用点 |
|---|---|---|---|---|
| GET | `/api/update-center/summary` | 管理 | 无，最近 30 项任务、快照、发布判定、计划和收件目录 | Updates |
| GET | `/api/update-center/system-status` | 管理 | 无，数据库、迁移、磁盘、备份、调度和近期任务错误 | Updates |
| GET | `/api/update-center/tasks/{task_id}` | 管理 | 任务详情、关联快照、重试记录与可用动作 | Updates |
| POST | `/api/update-center/tasks/{task_id}/retry` | 管理 | 无请求体，按原参数重试或续跑并关联父任务 | Updates、History |
| POST | `/api/update-center/run/{kind}` | 管理 | sid 仅限 specs，limit=8（1–50），登记并启动任务 | Updates、History、SpecCenter |
| POST | `/api/update-center/stop-sweep` | 管理 | task_id，停止当前目录补采，保留已完成记录 | Updates |
| PATCH | `/api/update-center/schedule` | 管理 | 体 enabled!,hours!（24–8760）,update_mode（auto、online、offline）,schedule_version | Updates |
| POST | `/api/update-center/offline-packages` | 管理 | 表单 file!，≤8 MiB，核验后暂存，需后续任务发布 | Updates |
| GET | `/api/update-center/snapshots/{idx}` | 管理 | fmt=csv 或 json、package，CSV 和月包要求整月复核通过 | Updates |
| GET | `/api/update-center/snapshots/{idx}/verify` | 管理 | 只读复核销量快照及逐页证据，不改变发布状态 | Updates |
| GET | `/api/update-center/compare.csv` | 管理 | mode=rank，另有 model、release，五月对照或修订记录 | Updates、DataManagement |
| GET | `/api/update-center/history.csv` | 管理 | 无，已发布完整月榜 | Updates |
| GET | `/api/update-center/nev-history.csv` | 管理 | 无，新能源子集，保留全榜排名 | Updates |
| GET | `/api/update-center/historical-groups.csv` | 管理 | 无，同月多排名核验明细 | Updates、DataManagement |
| GET | `/api/update-center/high-sales.csv` | 管理 | 无，高值核验 | Updates、DataManagement |
| GET | `/api/update-center/six-models.csv` | 管理 | 无，六车逐月核验 | Updates |
| GET | `/api/update-center/audited-sales.csv` | 管理 | 无，全部销量复核明细 | Updates、DataManagement |
| GET | `/api/update-center/history` | 管理 | 无，历史核验概览、文件清单与续跑信息 | History |
| GET | `/api/update-center/history/clean` | 管理 | 无，下载当前配置文件 get_specs_file() | History |
| GET | `/api/update-center/history/file/{idx}` | 管理 | −1 为 HTML 报告，其余按受控文件列表从 0 索引 | History |
| GET | `/api/update-center/autohome/search` | 管理 | q，检索车系目录 | SpecCenter |
| GET | `/api/update-center/autohome/summary` | 管理 | q,status,page=1,size=12（服务限制 1–100），配置页摘要 | SpecCenter |
| GET | `/api/update-center/autohome/pages/{idx}` | 管理 | 配置页证据、字段及核验结果 | SpecCenter |
| GET | `/api/update-center/autohome/export` | 管理 | scope=validated（兼容 approved），另有 captured、page，单页用 idx 或兼容 page_id，返回 CSV | SpecCenter |

## 审计发现与后续优先级

| 优先级 | 直接证据与影响 | 后续验收建议 |
|---|---|---|
| 高 | [实验服务](../../backend/services/experiment_service.py) 的 `save_experiment_run` 保留客户端纯摘要路径。完整比较需核验临时标记及输入，兼容路径允许提交 metrics 且标为仅摘要。发布校验检查完整性错误，未要求必须是完整快照，`published` 缺省为 true | 兼容读取旧档，发布须明确操作意图。论文、决策、排行与聚合仅允许已核对来源和方法的完整快照，分别测试旧摘要与完整实验 |
| 高 | [单车服务](../../backend/services/forecast_service.py) 仅接收名称及能源筛选，歧义会拒绝。市场详情可用厂商、编号和 variant 定位。当月统计可查不代表对应车系能预测 | 优先统一主体标识、有效期与别名证据，再扩展批量、品牌和细分预测，保留歧义拒绝用例 |
| 高 | 直接请求默认基准版和全部能源，Vue 初始选最新发布版和新能源汽车。`history.csv` 与 `nev-history.csv` 由 [更新服务](../../backend/services/update_service.py) 明确读取 EXTENDED。历史研究档案亦不随当前筛选变化 | 导出带来源、版本摘要、范围说明。覆盖省略请求头、同月重发、跨版本与固定档案四种情况 |
| 中 | 80 项仅 49 项绑定 response_model，剩余 31 项含文件、原始 JSON 和动态字典。保存比较、发布、资产审核、调度 4 个 JSON 请求体仅声明 dict。OpenAPI 无 securitySchemes，认证采用 Header 依赖。实查市场 CSV、单车 PDF、已存 Excel 和历史清洗文件的 200 声明为 application/json 空 schema | 逐项补全鉴权、版本头、文件媒体类型和失败响应，保留兼容别名。客户端 `api<T>` 使用类型断言，对关键字典增加结构验证 |
| 中 | 账号 version、资产 expected_reviewed_at、调度 schedule_version 为可选字段，旧调用可不校验目标版本。公开市场导出、质量摘要和算法目录权限有意不同 | 为新增写入口要求并发条件，检查旧客户端兼容策略。按部署场景复核数据公开范围和审计需求 |
| 中 | 现有 `/api/algorithms` 只读。专题多车比较限定研究档案，缺通用实验排队和状态、决策建议追溯、风险与质量报告双格式导出 | 保留核心路径和申请角色，按[升级计划](UPGRADE_ROADMAP.md)分期新增，并扩充 `tests/test_application.py` 及原兼容性清单 |

## 本轮核验与复现

使用项目虚拟环境、临时 SQLite 库、内置三角色答辩初始化和一个临时强制改密管理员。用 TestClient 在进程内发请求，未进入 lifespan，未启动调度或连接正在运行的服务。对本应拒绝的请求将路径变量替为 1，省略业务参数，验证授权会在进入业务逻辑之前拒绝。未将该探测计作全部正常业务或完整浏览器验收。

| 身份或检查 | 实测结果 |
|---|---|
| 游客请求全部受保护操作 | 64 次均为 401 |
| 新建管理员尚未完成首改 | 62 次均为 403 |
| viewer 访问分析、管理操作 | 56 次均为 403 |
| analyst 访问管理操作 | 34 次均为 403 |
| viewer 查报告列表、analyst 查资产、admin 查账号、首改前查本人 | 各 1 次，均为 200 |
| 非法版本值和两个相同的版本头 | 各 1 次，均为 400 |

上表 216 次拒绝检查按路由实际依赖分组。为避免路由错误降权后误被分到公开组，另对照固定清单和操作总数。行级隔离、写事务中权限变化及历史重放可进一步查阅 [权限测试](../../tests/api/test_permissions.py)、[请求完整性测试](../../tests/api/test_request_integrity.py)、[报告测试](../../tests/test_reports.py) 和 [应用装配测试](../../tests/test_application.py)。

从仓库根目录运行以下命令可独立核对本表与主要权限边界。临时库由系统分配并在退出后释放。代码只在本机进程内初始化答辩账号，未打开监听端口。

```bash
.venv/bin/python -B - <<'PY'
import os, re, logging, tempfile, secrets
from collections import Counter
from pathlib import Path
with tempfile.TemporaryDirectory() as directory:
    os.environ.update(NEV_PROFILE="showcase", NEV_DB_FILE=str(Path(directory) / "system.db"))
    from backend.main import app
    from backend.api.routers import ROUTERS
    from backend.api.dependencies import current_user, session_user, require_admin, require_analyst
    from backend.db.migrator import run_migrations
    from backend.services.auth_service import initialize_showcase
    from fastapi.testclient import TestClient
    guards = {current_user: "登录", session_user: "会话", require_admin: "管理", require_analyst: "分析"}
    routes = {(m, r.path): r for router in ROUTERS for r in router.routes for m in r.methods}
    roles = {k: next((guards[d.call] for d in r.dependant.dependencies if d.call in guards), "公开")
             for k, r in routes.items()}
    doc = Path("docs/audit/API_INVENTORY.md").read_text(encoding="utf8")
    rows = re.findall(r"^\| ([A-Z]+) \| `(/api/[^`]+)` \| (公开|会话|登录|分析|管理) \|", doc, re.M)
    paths = app.openapi()["paths"]
    assert len(rows) == len(routes) == 80 and len(paths) == 77
    assert roles == {(m, p): role for m, p, role in rows}
    assert routes.keys() == {(m.upper(), p) for p, methods in paths.items() for m in methods}
    print(Counter(roles.values()), sum(bool(r.response_model) for r in routes.values()))
    run_migrations()
    initialize_showcase()
    logging.getLogger("nev.requests").setLevel(logging.CRITICAL)
    client = TestClient(app)
    def login(username, password):
        result = client.post("/api/auth/login", json=dict(username=username, password=password))
        return {"Authorization": "Bearer " + result.json()["token"]}
    auth = {role: login("demo_" + role, "NEV@" + role.capitalize() + "26")
            for role in ("admin", "analyst", "viewer")}
    pw = secrets.token_hex(16)
    client.post("/api/admin/users", headers=auth["admin"],
                json=dict(username="initialtest", password=pw, role="admin")).raise_for_status()
    auth["initial"] = login("initialtest", pw)
    auth["guest"] = {}
    tally = Counter()
    for (method, path), role in roles.items():
        tier = ["公开", "会话", "登录", "分析", "管理"].index(role)
        for name in ["guest", "initial", "viewer", "analyst"][:tier]:
            response = client.request(method, re.sub(r"{[^}]+}", "1", path), headers=auth[name])
            assert response.status_code == (401 if name == "guest" else 403), (name, method, path)
            tally[name] += 1
    print(tally)
    for name, path in [("viewer", "forecast-runs"), ("analyst", "datasets"),
                       ("admin", "admin/users"), ("initial", "auth/me")]:
        assert client.get("/api/" + path, headers=auth[name]).status_code == 200
    for headers in [[("X-NEV-Version", "other")], [("X-NEV-Version", "extended")] * 2]:
        assert client.get("/api/health", headers=headers).status_code == 400
    client.close()
PY
```
