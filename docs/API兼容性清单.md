# API 兼容性与权限清单

接口清单覆盖 81 个业务路径、84 个业务操作。启动后可用 `/openapi.json` 复核方法与路径，并在路由和服务中检查角色及记录范围。同一路径的读取与写入分别授权。页面、静态文件和 FastAPI 文档单独列出。

## 访问范围

| 表中权限 | 游客 | viewer 普通用户 | analyst 分析员 | admin 管理员 | 操作数 |
|---|---|---|---|---|---:|
| 公开 | 可用 | 可用 | 可用 | 可用 | 18 |
| 登录 | — | 可用 | 可用 | 可用 | 8 |
| 分析 | — | — | 可用 | 可用 | 24 |
| 管理 | — | — | — | 可用 | 34 |

- 游客表示未登录，不建立账号。下表的登录、分析、管理权限适用于已完成首次改密的用户。管理员创建的账号在首次改密前只能访问公开接口、查看本人身份和修改本人密码。
- 受保护请求携带 `Authorization: Bearer <token>`，登录会话有效期 12 小时。文件下载也要带凭据。令牌缺失、过期或已失效通常返回 `401`。角色不足、尚未完成强制改密时访问业务接口、停用账号登录均返回 `403`。
- 涉及当前市场数据的请求可带 `X-NEV-Version: extended` 选择最新发布版本，省略此头时使用 `baseline`，也可显式传入 `baseline`。空值、其他值和重复头均返回 `400`。截止月份取 `/api/versions` 当前响应。研究补证版本用独立的 `release_id`。历史实验按保存时的数据读取。
- 报告列表、详情和下载共用可见范围。普通用户仅能访问已发布记录，下载内容为报告正文与业务结果。分析员和管理员在授权范围可导出含复现信息的完整快照，分析员仅能访问自己的记录，管理员可访问全部。列表在同一读事务中按权限过滤、计数和分页。请求页超出末页时返回最后一页，空列表的页码为 1。带有效父编号的详情另有 `can_open_parent`，表示当前账号能否打开来源实验。撤回后普通用户不能再获取该记录。数据集的分析员可见范围为本人上传或已审核通过的档案。
- 数据库记录编号的取值范围是 `1` 至 `9223372036854775807`。历史核验文件的清单下标另计。参数校验失败时，常规 `422` 响应只保留错误类别、位置和说明，客户端不能依赖 `input` 或 `ctx` 取回原值。会话在写事务前失效时返回 `401`，权限或账号版本变化可返回 `403`。保存失败不返回新实验编号。
- 表中 `{...}` 为路径变量，其余输入默认为查询参数，标明 JSON 时为请求体。默认响应为 JSON。错误原因通常在 `detail` 中。常见状态含业务参数错误 `400`、记录不存在或报告不可见 `404`、数据变化或运行冲突 `409`、参数校验失败 `422`。

## 页面及静态入口

| 浏览器入口 | 页面或资源 | 权限 |
|---|---|---|
| `/` | 与 `/web/` 共用同一份 Vue 首页，入口响应禁用直接缓存复用 | 公开 |
| `/web/`、`/web/{path}` | Vue 首页与构建产物，缺失的资源返回 404 | 公开 |
| `/docs`、`/docs/oauth2-redirect`、`/redoc`、`/openapi.json` | FastAPI 交互文档、授权跳转、参考文档、接口描述 | 公开 |
| `#/`、`#/analysis`、`#/vehicle`、`#/quality` | 市场总览、市场分析、车型详情、数据质量。`#/overview` 重定向到首页 | 公开 |
| `#/reports`、`#/reports?id={run_id}` | 报告中心、按实验编号打开详情、算法目录 | 登录 |
| `#/forecast`、`#/compare`、`#/research`、`#/datasets` | 需求预测、模型评估与比较、专题研究、数据资产 | 分析 |
| `#/admin`、`#/versions`、`#/governance` | 管理后台入口、数据版本、数据治理。后台入口默认进入数据版本页 | 管理 |
| `#/updates`、`#/history`、`#/users` | 数据采集任务、历史核验、用户与审计 | 管理 |

Vue 的 `#` 片段由浏览器解析。访问实验详情可直接打开 `/web/#/reports?id=123`，页面再请求 `GET /api/forecast-runs/123`。页面权限由 `web/src/router/index.ts` 控制，后端每次请求独立校验。

## 市场与数据质量

| 方法 | 路径 | 权限 | 输入 | 主要输出 | 主要调用页面 |
|---|---|---|---|---|---|
| `GET` | `/api/health` | 公开 | 无 | `status, sales_rows, spec_rows, months` | 运行检查、接口测试 |
| `GET` | `/api/versions` | 公开 | 无 | `baseline, extended, baseline_digest, extended_digest, approved_specs, spec_revision, showcase`。两版摘要可区分截止月相同的不同发布 | 全局会话与筛选 |
| `GET` | `/api/filters` | 公开 | 无 | `energy_types, makers, months, version_key, version_digest`。按请求指定版本返回同一快照的可选项 | 全局会话与筛选 |
| `GET` | `/api/overview` | 公开 | 可选 `energy_type` | `total_sales, vehicle_count, maker_count, latest_month, latest_sales, start_month, end_month, scope_rows, matched_rows, match_rate, energy_matched_ratio, all_sales_rows, all_energy_matched_rows, all_energy_match_rate, all_sales_start, all_sales_end, spec_rows, all_sales_volume, all_energy_matched_sales, all_energy_weighted_rate, nev_rows, energy_unmatched_rows, pending_verify_rows, energy_unknown_rows, version_digest` | 保留原查询口径，兼容已有调用 |
| `GET` | `/api/monthly` | 公开 | 可选 `energy_type` | `labels, values` | 保留原查询口径，兼容已有调用 |
| `GET` | `/api/top` | 公开 | 可选 `month, energy_type`，`limit=10`，范围 1–50 | `month, items`，每项含 `vehicle, maker, sales, energy_type, price_range, ambiguous` | 保留原查询口径，兼容已有调用 |
| `GET` | `/api/vehicles` | 公开 | 可选 `q, energy_type, start, end, maker`，`limit=100`，范围 1–500 | `items` 含 `vehicle, maker, energy_type, total_sales, latest_month, latest_sales, ambiguous, vehicle_id` | 市场总览、市场分析、需求预测、模型评估与比较 |
| `GET` | `/api/energy-distribution` | 公开 | 无 | `labels, sales, vehicles` | 保留原查询口径，兼容已有调用 |
| `GET` | `/api/market/vehicle` | 公开 | 必填 `vehicle`，可选 `start, end, energy_type, variant, maker, vehicle_id, version_digest` | 车型、厂商、历史、价格、排名、份额、版本和预测可用性。`variant` 选择具体能源行，`energy_type` 限制参照市场 | 车型详情 |
| `POST` | `/api/market/ask` | 公开 | JSON `question, version_digest, energy_type` | 公开月榜、动力增长贡献与充电月报的本机问答、来源和依据表 | 车市 AI 助手 |
| `POST` | `/api/forecast/ask` | 分析 | 同上 | 允许额外检索滚动检验误差 | 车市 AI 助手 |
| `GET` | `/api/market/freshness` | 公开 | 无，读取时不会触发联网 | `enabled, hours, mode, next_check, sales, charging` | 首页数据时效、能源局充电月报 |
| `GET` | `/api/market/overview` | 公开 | 可选 `start, end, energy_type, maker, vehicle` | `scope, kpis, monthly, energy, growth, top_vehicles, top_makers, meta, profile` | 市场总览、市场分析 |
| `GET` | `/api/market/ranking` | 公开 | 同总览筛选，可选 `version_digest, dim, q, sort, order, page, page_size` | `scope, dim, q, sort, order, page, page_size, pages, total, items, meta` | 市场分析 |
| `GET` | `/api/market/export.csv` | 公开 | 同总览筛选，可选 `version_digest, dim, q, sort, order, comparison, sample` | 带 UTF-8 BOM 的 CSV，导出全部匹配行，空结果返回提示行 | 市场分析 |
| `GET` | `/api/data-quality` | 公开 | 无 | `sales_rows, sales_start, sales_end, spec_rows, energy_match_rate, duplicate_keys, completeness_rate, warnings, coverage, specs_origin, raw_fields, continuity, anomalies, usability, field_quality, ingestion, live_validation, history, version_diff, provenance, metric_definitions, read_at, last_update_at, last_update_failed` | 数据质量 |
| `GET` | `/api/admin/data-versions` | 管理 | 无 | `versions, version_diff, live_validation, last_task, governance`。整版发布与批次执行时间无可靠记录时为 `null`。各自独立保留入库和取证时间 | 数据版本、数据治理 |
| `GET` | `/api/data-quality/energy-review` | 分析 | 必填 `version_digest`，可选 `review_digest,q,start,end,kind,gap,sort,order,page,page_size,fmt` | `version_key, version_digest, review_digest, sources, summary, gaps, monthly, total, page, page_size, items`。明细分类 `all/direct/alias/group/pending` 只影响行明细。支持 `records.csv` 和 `monthly.csv`，试算不改发布数据 | 数据质量 |
| `GET` | `/api/data-quality/issues` | 分析 | 必填 `version_digest`，可选 `kind, month, maker, q, page, page_size` | `version_key, version_digest, kind, month, maker, q, total, page, page_size, items`。含原因、依据、能源归类与缺失字段，多排名组含 `members` | 数据质量 |

### 市场筛选、榜单和导出

- `start` 和 `end` 采用 `YYYY-MM`，含首尾月份。起始月晚于结束月返回 `400`。厂商按名称精确匹配，`vehicle` 使用完整车系名。查询候选时用 `/api/vehicles` 的 `q` 搜索车型或厂商。直接调用时省略 `energy_type` 包含全部能源，查看新能源样本请传 `新能源汽车`。
- `scope` 返回实际命中行数、观测月份数及首末月。`kpis`、月销量、能源结构、车型与厂商前十使用相同筛选。车系数按名称去重，销量单位为辆。环比与同比只使用范围内上一自然月和去年同月，基数为零或缺失时返回 `null`。`profile` 统计当前版本全部样本，`meta` 含版本摘要、截止月份、在线更新时间和指标定义。无在线更新时间时 `updated_at` 为 `null`。
- 榜单按车型（`dim=vehicle`，默认）、厂商（`dim=maker`）或品牌（`dim=brand`）查询。`q` 在榜单中查找名称或厂商，份额的分母仍为总览筛选范围内的总销量。默认 `sort=sales&order=desc`，可按 `name, sales, share, latest_sales, mom, yoy` 升降序排列，厂商榜另支持 `vehicles`。累计销量名次不随榜内搜索、排序或翻页改变。品牌未识别组无名次。`latest_month` 为共同末月，无当月观测时 `latest_sales` 和同期变化为空。`last_observation, last_observed_sales` 单列车系末次观测。详情的 `market_start, market_end` 为市场参照期。默认从第 1 页开始，每页 10 行，最多 100 行。导出沿用榜单搜索和排序，忽略分页，另支持月度（`dim=monthly`）和能源结构（`dim=energy`）导出。
- 增长拆解使用总览的 `growth.yoy` 和 `growth.mom`。本期取指定止月，未指定时取筛选内最后观测月。基期为筛选内去年同月或上一自然月。分项见 `items`，同车系对照见 `matched.breakdown`。无观测时 `growth` 为空对象。导出选择 `dim=growth`，参数 `comparison=yoy`（默认）或 `mom`，`sample=all`（默认）或 `matched`。无法配对时不以全样本替代同车系。
- 查询榜单和导出时可将总览的 `meta.version_digest` 作为 `version_digest` 传回，并保持 `X-NEV-Version` 一致。摘要须为 64 位小写十六进制值。与当前版本不符时返回 `409`，应重新获取总览再查询或导出。省略摘要时使用请求当时的版本。

能源补证明细中，`kind=pending` 时可传 `gap` 筛选待核验原因。可选值为 `early, missing, maker, directory, identity, correction, unknown, conflict`，其他组合返回 400。按月份、关键词限定范围后，`gaps` 列出各原因的行数与涉及销量，`gap` 只过滤逐行结果及其 CSV。明细中 `trace` 可溯源到证据文件与行列，晚于销量月份的证据只供追踪。

### 兼容接口与数据质量

原 `/api/overview` 的 `scope_rows` 是筛选命中的销量记录数。`matched_rows, match_rate, energy_matched_ratio` 继续按筛选结果计算。`all_energy_match_rate` 为全版已识别行数除以全版销量行数再乘 100，与质量页 `energy_match_rate` 在同一版本摘要下相等。`all_energy_weighted_rate` 按销量（辆）加权，与 `coverage.weighted_rate` 相等。百分比无分母时为 `null`。输入、发布表和当前库统计详见[数据资产说明](数据资产管理说明.md)。排行榜或搜索结果的 `ambiguous=true` 表示仅凭车系名无法唯一定位，预测和对比保持 `409` 保护。

数据质量明细使用质量汇总中 `provenance.version_digest` 的 64 位小写十六进制值，版本请求头须一致。摘要不符返回 `409`，重新加载汇总并从第一页查起。`kind` 可取 `unclassified`（默认，尚不能明确分类）、`unmatched`、`pending`、`unknown`、`missing`、`volatility`、`gap`、`ambiguous` 或 `multi_rank`。月份格式为 `YYYY-MM`，厂商精确匹配，`q` 在车系名、厂商或编号中查子串。页码从 1 开始，默认 20 条，最多 100 条。多排名按组计数，其他类型按记录计数。

## 认证、账号与审计

| 方法 | 路径 | 权限 | 输入 | 主要输出 | 主要调用页面 |
|---|---|---|---|---|---|
| `POST` | `/api/auth/register` | 公开 | JSON 仅接收 `username, password` | `created, role, user_id, message`。注册角色固定为 `viewer` | 登录 / 注册 |
| `POST` | `/api/auth/login` | 公开 | JSON `username, password` | `token, expires_at, user`。身份字段同 `me`，成功后更新最近登录时间 | 登录 / 注册 |
| `GET` | `/api/auth/me` | 登录 | 当前会话 | `id, username, role, must_change_password` | 全局会话 |
| `POST` | `/api/auth/change-password` | 登录 | JSON `current_password, new_password`，仅限本人 | `logged_out`。新密码须与当前不同，成功后该账号全部会话失效 | 修改密码 |
| `POST` | `/api/auth/logout` | 公开 | 可选 `Authorization`，提供时注销对应会话 | `logged_out` | 全局会话 |
| `GET` | `/api/admin/users` | 管理 | 可选 `q, role, is_active, page, page_size` | `items, roles, role_descriptions, page, page_size, total, summary` | 用户管理 |
| `POST` | `/api/admin/users` | 管理 | JSON `username, password`，可选 `role`，默认 `viewer` | 返回新账号摘要。首登必须改密，重名返回 `409` | 用户管理 |
| `PATCH` | `/api/admin/users/{user_id}` | 管理 | JSON 至少含 `role` 或布尔型 `is_active`，可带 `version` | 返回账号摘要。过期编辑冲突返回 `409`，目标不存在返回 `404` | 用户管理 |
| `GET` | `/api/admin/audit-logs` | 管理 | 可选 `actor, target, target_id, action, result, start, end, page, page_size`，保留 `limit` | `items, page, page_size, total, matched_total`。每条含操作者、目标、事件、结果、详情和时间 | 操作审计、用户详情 |

用户名为 3–24 位英文字母、数字或下划线，密码至少 8 位。仅部署者可在没有启用管理员时通过[本机命令](本机部署与备份恢复.md)初始化管理员。角色限 `viewer`、`analyst`、`admin`。账号摘要返回 `id, username, role, role_description, is_active, status_label, created_at, last_login_at, version, must_change_password`。历史登录时间缺失时为 `null`。启停与角色修改会校验操作者和目标，不允许降级或停用自己，也要保留至少一名启用管理员。重复提交相同状态不重复记变更日志。

两份列表都可从第 1 页开始分页，分页默认 20 条、最多 100 条。用户列表无分页参数时返回全部命中项。`q` 按用户名查子串，`total` 为检索总数，`summary` 始终返回全库的 `total, active, inactive, active_admins`。审计列表的 `total` 保留本页条数，`matched_total` 为匹配总数，未传分页参数时按原 `limit` 返回，默认 100 条、最多 500 条。

审计的 `actor` 查操作者名称，`target` 查目标用户名，`target_id` 精确查用户编号。事件和结果按值过滤，时间用含首尾的 ISO 日期时间，建议附带时区，缺省按 UTC。账号事件包括 `user.register`、`user.init_admin`、`user.create`、`user.role`、`user.disable`、`user.enable` 和 `user.change_password`。旧日志保留原文。

## 销量预测、算法与报告

| 方法 | 路径 | 权限 | 输入 | 主要输出 | 主要调用页面 |
|---|---|---|---|---|---|
| `GET` | `/api/forecast/recommendation` | 分析 | 必填 `vehicle`，可选 `energy_type, horizon`，周期限 1、3、6、12 | `algorithm, periods`，含各周期折次、误差、状态、原始误差最低项 `best_algorithm`、逐折稳健筛选结果 `recommended_algorithm`、说明 `recommendation_note` 和 `holdout` 独立时间检验 | 预测、比较 |
| `GET` | `/api/forecast/recommendation/windows` | 分析 | 可选 `study=rolling/peer`，默认 rolling | 默认返回原九期档案。peer 返回 `algorithm, parameters, sources, historical, additional, pending`。均不随当前版本变化。参数非法返回 422，档案损坏返回 409，缺失返回 503 | 模型评估与比较 |
| `GET` | `/api/forecast/recommendation/study` | 分析 | 无，固定历史实验，不随市场筛选变化 | 多车检验档案 `cutoff, test_months, summary, records, version, libraries, parameters, sources, frozen_digest`。摘要不匹配返回 409，档案不可读返回 503 | 模型评估与比较 |
| `POST` | `/api/forecast/reports` | 分析 | 必填 `vehicle, horizon, expected_digest`，可选 `energy_type, algorithm` | `id, saved`，由服务端计算单车报告，摘要过期返回 `409` | 需求预测 |
| `GET` | `/api/forecast/context` | 分析 | 必填 `vehicle, version_digest`，可选 `energy_type, horizon=3`，周期限 1、3、6、12 | 销量代理对照、报价覆盖、逐折实绩、预测及外推。`factors` 含四项外部因素的可见记录、单项与联合预测、配对及共同窗口误差、可选的全样本对照。短样本返回原因，快照变化返回 409 | 需求预测 |
| `GET` | `/api/forecast/history` | 分析 | 必填 `vehicle`，可选 `energy_type` | `vehicle, maker, energy_type, history_months, history_labels, history_values, observations, mode, stale, as_of, last_observation, date_note, version, version_key, version_digest` | 需求预测、模型评估与比较 |
| `GET` | `/api/forecast` | 分析 | 必填 `vehicle`，可选 `energy_type, algorithm`，`horizon=6`，范围 1–12 | `mode, model, selected_model, algorithm, as_of, last_observation, history_labels, history_values, observations, forecast_labels, forecast_values, metrics, version_digest`。样本滞后返回 `409` | 需求预测 |
| `GET` | `/api/compare` | 分析 | 必填 `vehicle`，可选 `energy_type`，`horizon=6`，范围 1–12 | `version, spec_revision, history_labels, history_values, train_months, test_months, stale, results, best_by_rmse, protocol, input_digest, snapshot_token`。滞后样本仅回测 | 模型评估与比较 |
| `GET` | `/api/algorithms` | 登录 | 无 | `items, libraries`，含算法分类、实现位置、预设参数、最短训练月数、依赖、可用性及原因 | 需求预测、报告中心 |
| `GET` | `/api/experiment/export.xlsx` | 分析 | `vehicle, energy_type, horizon` 同对比接口，可选 `version_digest` | 按当前请求重新计算，返回对比实验 Excel。指定摘要与当前版本不符时返回 409 | 需求预测、模型评估与比较 |
| `GET` | `/api/experiment/report.md` | 分析 | `vehicle, energy_type, horizon` 同对比接口，可选 `version_digest` | 按当前请求重新计算，返回对比实验 Markdown。指定摘要与当前版本不符时返回 409 | 需求预测、模型评估与比较 |
| `POST` | `/api/forecast-runs` | 分析 | JSON `comparison` 传回完整对比响应，含临时校验标记。兼容原 `vehicle, energy_type, horizon, algorithm, metrics` 摘要提交 | `id, saved`。账号、样本、版本或结果校验失败返回 `409` | 模型评估与比较 |
| `GET` | `/api/forecast-runs` | 登录 | 可选 `vehicle, energy_type, algorithm, username, date_from, date_to, version, kind, compact, page, page_size` | `items, total, page, page_size`，默认包含 `metrics, result` 和按角色过滤的序列化字段 | 报告中心 |
| `GET` | `/api/forecast-runs/{run_id}` | 登录 | 实验编号 | 单条记录含 `kind, title, parent_id, config, metrics, result, status, summary_only, can_rerun`，结果按类型存入 `result.single`、`result.comparison` 或 `result.research` | 报告中心 |
| `POST` | `/api/forecast-runs/{run_id}/inventory-plan` | 分析 | 原单车报告、月初库存、已确认到货、需求或份额、提前期、目标库存。导出时传 `format=xlsx` 和上次响应的 `plan_digest` | 返回库存试算及摘要，或两张表的工作簿。版本或输入不一致返回 `409`，详见[库存试算](质量目标与持续验收.md#库存试算) | 报告中心 |
| `GET` | `/api/forecast-runs/{run_id}/outcomes` | 分析 | 本人或管理员有权查看的单车报告，`X-NEV-Version` 指定复核版本 | `forecast_digest, version_digest, cutoff, energy_type, paired, points, metrics, note`。按原报告整数预测核对，缺测为空，不写回原档 | 报告中心 |
| `GET` | `/api/forecast-runs/{run_id}/export.xlsx` | 登录 | 实验编号 | 从已存实验导出 Excel，单车报告含可编辑图表，其他类型为分析员与管理员附快照分片 | 报告中心、模型评估与比较 |
| `GET` | `/api/forecast-runs/{run_id}/report.pdf` | 登录 | 有权限的单车报告编号 | 从已保存记录渲染中文 PDF，其他类型返回 `409` | 报告中心 |
| `GET` | `/api/forecast-runs/{run_id}/report.md` | 登录 | 实验编号 | 从已存实验导出 Markdown | 报告中心、模型评估与比较 |
| `POST` | `/api/forecast-runs/{run_id}/rerun` | 分析 | 本人或管理员可见的实验编号，无请求体 | `id, saved`。用冻结输入重跑并生成私有子记录，输入不全或摘要不符返回 `409` | 报告中心 |
| `PATCH` | `/api/admin/forecast-runs/{run_id}/publish` | 管理 | JSON `published` 布尔值，传 `false` 撤回 | `id, status`，状态为 `published` 或 `private` | 报告中心 |

`/api/forecast/history` 读取车系最近一段连续月销量，不触发拟合。找不到车型时返回 `404`，同名车系身份不唯一时返回 `409`。单车预测至少需要 8 个月连续销量，指定算法还需满足其最短训练期。

算法目录还提供单车实验项 `kind=single`。指定 `algorithm=车群季节修正` 时须同时传 `energy_type=新能源汽车`、`horizon=3`。至少 17 个连续月，车群至少 10 个车系。范围或样本长度不满足返回 400，车群不足返回 409。响应 `peer_inputs` 含参数、预测和历史验证的标定结果。创建报告只接受用户选择和预期版本摘要，拒绝客户端提交的标定参数。公开报告不提供原始车群输入对象。

推荐响应中的 `periods[].holdout` 增加固定加权对照 `weighted`，在符合条件的三个月检验中可有 `peer`、`peer_count`。若某个额外对照不可算，保留可用结果并通过 `weighted_note` 或 `peer_note` 解释。两者不改变原滚动评选和历史归档。

`/api/forecast` 省略 `algorithm` 或传 `auto` 时沿用原自动选择流程，响应中的 `algorithm` 为 `null`。也可传入算法目录中 `kind=compare` 的可用算法名称，包括对比结果中的 `best_by_rmse`。未知名称或训练月份不足返回 `400`。实际执行的模型见 `model`，留出验证使用的模型见 `metrics.validation_model`。可评估时返回 MAE、RMSE、MAPE 和 sMAPE，无法验证时 `metrics` 可为 `null`。历史销量与未来估计值分别读取 `history_values` 和 `forecast_values`。

车型和执行人支持子串匹配。能源类型、记录算法、版本按值匹配，版本可用 `baseline`、`extended` 或完整名称。日期采用北京时间 `YYYY-MM-DD`，含首尾两天。`kind` 可选 `single`、`compare`、`rolling`、`battery`。页码从 1 开始，每页最多 200 条，管理员默认 200 条，其余默认 100 条。`compact=true` 省略完整结果及原始 JSON 字段，详情按需另取。参见[实验记录和报告说明](实验记录和报告说明.md)。

普通用户的列表、详情及相应的 `*_json` 序列化字段只返回已发布的业务结果，不包含研究原始输入、归档摘要、模型参数或依赖版本，`can_rerun` 固定为 `false`。分析员和管理员在原权限范围内仍可查看完整快照。

若列表条目标有 `integrity_error=true`，服务端已隐藏该条记录的结果。查看详情、下载、重跑和发布都会返回 `409`，管理员仍可撤回发布。

## 数据资产与研究补证

| 方法 | 路径 | 权限 | 输入 | 主要输出 | 主要调用页面 |
|---|---|---|---|---|---|
| `GET` | `/api/datasets` | 分析 | 无 | `items, system_assets, active_sources, source_categories, note` | 数据资产 |
| `GET` | `/api/datasets/{dataset_id}` | 分析 | 归档编号 | `source_type, version, time_range, columns, sha256, verified, row_count, quality_report, usage_scope, reviewed_at` 等。`sha256` 为登记值，`verified` 表示原件复核结果 | 数据资产 |
| `POST` | `/api/datasets/upload` | 分析 | multipart 字段 `file`，CSV 或 XLSX，不超过 50 MiB | `id, filename, rows, sha256, source_type, status, usage_note`。同一上传人重复提交相同教师模板时复用已归档记录 | 数据资产 |
| `PATCH` | `/api/admin/datasets/{dataset_id}/review` | 管理 | JSON `decision`，兼容 `action`，取 `approve` 或 `reject`。可传 `expected_reviewed_at`，首次审核填 `null` | `id, status, source_type, note`。审核状态过期或通过前原件校验失败返回 `409` | 数据资产 |
| `DELETE` | `/api/datasets/{dataset_id}` | 管理 | 归档编号，可选 `expected_reviewed_at`，尚未审核时传空串 | `deleted` 为已删除的编号，`cleanup_pending=true` 表示待清理文件仍在磁盘上，审核状态过期返回 `409` | 数据资产 |
| `GET` | `/api/research/overview` | 分析 | 可选正整数 `release_id`，缺省使用内置补证包 | `books, version, version_digest, release_id, releases, supplement_count, digest, checked, methods`，含车系核对或电池月份 | 专题研究 |
| `POST` | `/api/research/comparison` | 分析 | `books` 选 2–4 个档案，`horizon` 支持 1、3、6，可选 `gate, change_pct, release_id` | `vehicles, months, scenarios`，销量、容量和需求量分列，`vehicles[].ablation` 对照基线、回归、特征修正 | 专题研究 |
| `POST` | `/api/research/rolling` | 分析 | JSON `book, release_id, save, gate`，可选 `expected_digest, expected_supplement` 防止保存时样本变化，`gate=0.25`，范围 0–1 | `id, series, metrics, scores, details, later, reference, events, checks, protocol` | 专题研究 |
| `POST` | `/api/research/battery` | 分析 | JSON `book, release_id, save`，可选 `expected_digest, expected_supplement, cutoff` 和 `information_date`（YYYY-MM-DD），`horizon=6` 为 1–12，`method=3` 为 0–3，`change=0` 为 −100 至 200 | `id, series, metrics, scores, details, later, vehicles, protocol` | 专题研究 |
| `POST` | `/api/research/sync` | 管理 | 无 | `id, release_id, inserted, message`。校验内置补证包并按摘要归档 | 专题研究 |
| `POST` | `/api/research/collect` | 管理 | JSON `domain, month, url`，可选正整数 `base_id`。领域为 `industry`、`battery` 或 `structure`，限支持的公开页面 | `id, release_id, message, items`。新增补证版本，使用时显式选择。指定的基础批次不存在时返回 `404`，不会创建采集任务 | 专题研究 |

两种研究计算均要求 `book` 为概览中对应模板的 `key`（64 位小写十六进制摘要）。`release_id` 可选，默认 `save=false` 时 `id` 为空，传 `true` 时直接生成报告编号。研究月份格式为 `YYYY-MM`。电池概览返回可用的 `cutoffs`，信息日分别限制装车量最终训练区间、乘用车结构与容量的可用月份，未知日期按次月末推定。电池算法编号依次为上月值、上年同月、近三月均值、近十二月阻尼趋势。`change` 是乘用车销量变化百分比。教师数据和补证包不覆盖市场主表。

## 更新中心、调度与运行状态

| 方法 | 路径 | 权限 | 输入 | 主要输出 | 主要调用页面 |
|---|---|---|---|---|---|
| `GET` | `/api/update-center/summary` | 管理 | 无 | `config, offline, parameters, gate, source, items, jobs, next_capture, policy, busy, current, versions`，兼容新字段 `snapshots, runs, october, may, autohome`，`snapshots[].observed_at` 为采集完成时间，`created` 为建档时间，复核未通过时 `sales` 为空 | 数据采集任务、历史核验 |
| `GET` | `/api/update-center/system-status` | 管理 | 无 | `api_health, sqlite_connected, schema_version, disk_free_bytes, backup_count, latest_backup, busy, scheduler, active_data_version, recent_tasks, recent_errors` | 数据采集任务 |
| `GET` | `/api/update-center/tasks/{task_id}` | 管理 | 任务编号 | `task, related_snapshots, related_spec_pages, retry_attempts_logged, retry_logs, supported_actions` | 数据采集任务、历史核验 |
| `POST` | `/api/update-center/tasks/{task_id}/retry` | 管理 | 历史任务编号 | `id, kind, retried_from`。沿用原参数并新建关联任务，原任务运行中或缺少关键重放依据时返回 `409` | 数据采集任务、历史核验 |
| `POST` | `/api/update-center/run/{kind}` | 管理 | `kind` 取 `offline, verify, next, both, specs, catalog, sweep, full, transfer` 之一。可选 `sid` 仅供 `specs`，`limit=8`，范围 1–50 | `id`，已有运行任务时返回 `409` | 数据采集任务、历史核验 |
| `POST` | `/api/update-center/stop-sweep` | 管理 | 可选 `task_id`，新版页面传入正在显示的任务编号 | `message`。请求在当前采集页完成后停止。任务已更换或无可停止批次时返回 `409`。旧客户端省略编号时作用于当前批次 | 数据采集任务、历史核验 |
| `PATCH` | `/api/update-center/schedule` | 管理 | JSON `enabled` 布尔值、`hours` 整数，范围 24–8760，可选 `update_mode` 为 `auto, offline, online`。页面提交读取时的 `schedule_version`，旧客户端省略时维持原行为 | `enabled, hours, update_mode, schedule_version, next_run_iso`。计划版本冲突返回 409，不覆盖已保存的计划 | 数据采集任务 |
| `GET` | `/api/update-center/compare.csv` | 管理 | `mode=rank`，另可选 `model, release` | 按排名、车系或复核口径导出 CSV | 数据采集任务 |
| `POST` | `/api/update-center/offline-packages` | 管理 | `multipart/form-data` 的 `file`，最大 8 MiB | `name, month, sha256, row_count, created`，仅校验暂存。用 `run/offline` 或定时任务发布 | 数据采集任务 |
| `GET` | `/api/update-center/snapshots/{idx}/verify` | 管理 | 销量快照编号 | `status, message, evidence, sales, page_count, row_count, sha256` 等。只读复核 | 数据采集任务 |
| `GET` | `/api/update-center/snapshots/{idx}` | 管理 | 销量快照编号，`fmt=csv`、`json` 或 `package` | 有效 JSON 原文可供排查。CSV 和离线包须整月复核通过，否则返回 `409`。旧格式月包还须与原件完全一致 | 数据采集任务 |

动态任务地址展开后，`POST /api/update-center/run/full` 执行全量核验，`POST /api/update-center/run/transfer` 投递在售快照，`POST /api/update-center/run/specs?sid=123&limit=1` 指定车系。三者共用同一项路由和管理员权限。

## 车型配置、历史核验与导出

| 方法 | 路径 | 权限 | 输入 | 主要输出 | 主要调用页面 |
|---|---|---|---|---|---|
| `GET` | `/api/update-center/autohome/search` | 管理 | 可选 `q` | 最多 40 条车系数组，含 `sid, name, brand, maker, price` | 数据采集任务 · 在售车系 |
| `GET` | `/api/update-center/autohome/summary` | 管理 | 可选 `q, status`，`page=1, size=12`，每页最多 100 条 | `items, filtered, page, size, approved_specs` | 数据采集任务 · 在售车系 |
| `GET` | `/api/update-center/autohome/pages/{idx}` | 管理 | 车型页面编号 | `id, sid, url, sha256, at, status, items`，含逐字段核验结果 | 数据采集任务 · 在售车系 |
| `GET` | `/api/update-center/autohome/export` | 管理 | `scope=validated`，另可选 `approved, captured, page`。单页按 `idx`，兼容 `page_id` | `autohome_{scope}.csv` | 数据采集任务 · 在售车系 |
| `GET` | `/api/update-center/history` | 管理 | 无 | `data, baseline, files, bundled, resume` | 历史核验 |
| `GET` | `/api/update-center/history/clean` | 管理 | 无 | 汽车之家清洗主表 CSV | 历史核验 |
| `GET` | `/api/update-center/history/file/{idx}` | 管理 | `idx=-1` 为 HTML 报告，其余按历史接口 `files` 从 0 索引 | 对应核验文件 | 历史核验 |
| `GET` | `/api/update-center/history.csv` | 管理 | 无 | `validated_history.csv`，原始基线与已通过的新增月份 | 数据采集任务 |
| `GET` | `/api/update-center/nev-history.csv` | 管理 | 无 | `nev_history.csv`，新能源筛选保留原榜排名 | 数据采集任务 |
| `GET` | `/api/update-center/historical-groups.csv` | 管理 | 无 | `historical_groups.csv`，历史分组核验 | 数据采集任务 |
| `GET` | `/api/update-center/high-sales.csv` | 管理 | 无 | `high_sales.csv`，高值核验 | 数据采集任务 |
| `GET` | `/api/update-center/six-models.csv` | 管理 | 无 | `six_models.csv`，六车型逐月核验 | 数据采集任务 |
| `GET` | `/api/update-center/audited-sales.csv` | 管理 | 无 | `audited_sales.csv`，销量复核明细 | 数据采集任务 |

业务路由位于 [backend/api/routers](../backend/api/routers/)，由[应用工厂](../backend/app.py)装配。维护清单时应同时检查应用工厂、静态挂载、路由权限依赖和数据行访问范围，避免只扫描单个入口模块。
