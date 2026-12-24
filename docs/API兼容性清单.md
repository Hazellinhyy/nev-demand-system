# API 兼容性与权限清单

2026-12-23 在隔离 SQLite 库上加载 `backend.main.app`，按实际 `/openapi.json` 的方法与路径去重，并核对注册路由上的权限依赖。共 58 个业务路径、60 个业务操作。同一路径的读取与写入分别授权。页面、静态文件和 FastAPI 文档单独列出。

## 访问范围

| 表中权限 | 访客 | viewer 只读用户 | analyst 分析员 | admin 管理员 | 操作数 |
|---|---|---|---|---|---:|
| 公开 | 可用 | 可用 | 可用 | 可用 | 12 |
| 登录 | — | 可用 | 可用 | 可用 | 6 |
| 分析 | — | — | 可用 | 可用 | 12 |
| 管理 | — | — | — | 可用 | 30 |

- 受保护请求携带 `Authorization: Bearer <token>`，登录会话有效期 12 小时。文件下载也要带凭据。令牌缺失或过期通常返回 `401`，角色不足或账号停用返回 `403`。
- 涉及当前市场数据的请求可带 `X-NEV-Version: extended` 选择自动更新版，缺省或其他值使用 `baseline`。截止月份取 `/api/versions` 当前响应。研究补证版本用独立的 `release_id`。历史实验按保存时的数据读取。
- 报告列表、详情和下载共用可见范围。只读用户仅能访问已发布记录，分析员仅能访问自己的记录，管理员可访问全部。列表在权限过滤后统计和分页。撤回后只读用户不能再获取该记录。数据集的分析员可见范围为本人上传或已审核通过的档案。
- 表中 `{...}` 为路径变量，其余输入默认为查询参数，标明 JSON 时为请求体。默认响应为 JSON。错误原因通常在 `detail` 中。常见状态含业务参数错误 `400`、记录不存在或报告不可见 `404`、数据变化或运行冲突 `409`、参数校验失败 `422`。

## 页面及静态入口

| 浏览器入口 | 页面或资源 | 权限 |
|---|---|---|
| `/` | 应用启动时存在 `web/dist/index.html` 则优先返回 Vue 首页，否则返回旧版首页 | 公开 |
| `/legacy`、`/static/{path}` | 旧版首页和 `frontend/` 下静态资源 | 公开 |
| `/web/`、`/web/{path}` | 已构建的 Vue 首页及资源。构建完成后需重新启动未挂载该目录的服务 | 公开 |
| `/docs`、`/docs/oauth2-redirect`、`/redoc`、`/openapi.json` | FastAPI 交互文档、授权跳转、参考文档、接口描述 | 公开 |
| `#/`、`#/analysis`、`#/quality` | 市场总览、市场分析、数据质量。`#/overview` 重定向到首页 | 公开 |
| `#/reports`、`#/reports?id={run_id}` | 报告中心、按实验编号打开详情、算法目录 | 登录 |
| `#/forecast`、`#/compare`、`#/research`、`#/datasets` | 销量预测、多模型对比、教师数据与需求预测、数据资产 | 分析 |
| `#/updates`、`#/history`、`#/users` | 任务与运行监控、历史年款核验、用户与权限 | 管理 |

Vue 的 `#` 片段由浏览器解析。旧版对比页 `/legacy#compare` 可跳转到 `/web/#/reports?id=123`，页面再请求 `GET /api/forecast-runs/123`。页面权限由 `web/src/router/index.ts` 控制，后端每次请求独立校验。

## 市场与数据质量

| 方法 | 路径 | 权限 | 输入 | 主要输出 | 主要调用页面 |
|---|---|---|---|---|---|
| `GET` | `/api/health` | 公开 | 无 | `status, sales_rows, spec_rows, months` | 运行检查、接口测试 |
| `GET` | `/api/versions` | 公开 | 无 | `baseline, extended, approved_specs, spec_revision` | 全局会话与筛选 |
| `GET` | `/api/filters` | 公开 | 无 | `energy_types, makers, months` | 全局会话与筛选 |
| `GET` | `/api/overview` | 公开 | 可选 `energy_type` | `total_sales, vehicle_count, maker_count, latest_month, latest_sales, matched_rows, match_rate, start_month, end_month` | 市场总览、市场分析 |
| `GET` | `/api/monthly` | 公开 | 可选 `energy_type` | `labels, values` | 市场总览、市场分析 |
| `GET` | `/api/top` | 公开 | 可选 `month, energy_type`，`limit=10`，范围 1–50 | `month, items`，每项含 `vehicle, maker, sales, energy_type, price_range` | 市场总览、市场分析 |
| `GET` | `/api/vehicles` | 公开 | 可选 `q, energy_type`，`limit=100`，范围 1–500 | `items` 含 `vehicle, maker, energy_type, total_sales, latest_month, latest_sales` | 市场分析、销量预测、多模型对比 |
| `GET` | `/api/energy-distribution` | 公开 | 无 | `labels, sales, vehicles` | 市场总览、市场分析 |
| `GET` | `/api/data-quality` | 公开 | 无 | `sales_rows, sales_start, sales_end, spec_rows, energy_match_rate, duplicate_keys, completeness_rate, warnings, version_diff, provenance, metric_definitions` | 数据质量 |

## 认证、账号与审计

| 方法 | 路径 | 权限 | 输入 | 主要输出 | 主要调用页面 |
|---|---|---|---|---|---|
| `POST` | `/api/auth/register` | 公开 | JSON `username, password`。用户名为 3–24 位英数字或下划线，密码至少 8 位 | `created, role, user_id, message`。首账号为管理员，后续默认为只读用户 | 全局会话与筛选 |
| `POST` | `/api/auth/login` | 公开 | JSON `username, password` | `token, expires_at, user` | 全局会话与筛选 |
| `GET` | `/api/auth/me` | 登录 | 当前会话 | `id, username, role` 等 | 全局会话与筛选 |
| `POST` | `/api/auth/logout` | 公开 | 可选 `Authorization`，提供时注销对应会话 | `logged_out` | 全局会话与筛选 |
| `GET` | `/api/admin/users` | 管理 | 无 | `items, roles, role_descriptions` | 用户与权限 |
| `PATCH` | `/api/admin/users/{user_id}` | 管理 | JSON 可单独提交 `role` 或 `is_active`，保护本人和最后一名启用的管理员 | `id, username, role, is_active, status_label` | 用户与权限 |
| `GET` | `/api/admin/audit-logs` | 管理 | `limit=100`，范围 1–500 | `items, total`，含操作人、动作、对象、结果、详情及时间 | 用户与权限 |

## 销量预测、算法与报告

| 方法 | 路径 | 权限 | 输入 | 主要输出 | 主要调用页面 |
|---|---|---|---|---|---|
| `GET` | `/api/forecast` | 分析 | 必填 `vehicle`，可选 `energy_type`，`horizon=6`，范围 1–12 | `mode, model, as_of, last_observation, history_labels, history_values, observations, forecast_labels, forecast_values, metrics`。样本滞后返回 `409` | 销量预测 |
| `GET` | `/api/compare` | 分析 | 必填 `vehicle`，可选 `energy_type`，`horizon=6`，范围 1–12 | `version, spec_revision, history_labels, history_values, train_months, test_months, stale, results, best_by_rmse, protocol, input_digest, snapshot_token`。滞后样本仅回测 | 多模型对比 |
| `GET` | `/api/algorithms` | 登录 | 无 | `items, libraries`，含算法分类、实现位置、预设参数、最短训练月数、依赖、可用性及原因 | 报告中心 |
| `GET` | `/api/experiment/export.xlsx` | 分析 | `vehicle, energy_type, horizon` 同对比接口 | 按当前请求重新计算，返回 Excel | 多模型对比 |
| `GET` | `/api/experiment/report.md` | 分析 | `vehicle, energy_type, horizon` 同对比接口 | 按当前请求重新计算，返回 Markdown | 多模型对比 |
| `POST` | `/api/forecast-runs` | 分析 | JSON `comparison` 传回完整对比响应，含临时校验标记。兼容原 `vehicle, energy_type, horizon, algorithm, metrics` 摘要提交 | `id, saved`。账号、样本、版本或结果校验失败返回 `409` | 多模型对比 |
| `GET` | `/api/forecast-runs` | 登录 | 可选 `vehicle, energy_type, algorithm, username, date_from, date_to, version, kind, compact, page, page_size` | `items, total, page, page_size`，默认包含原有 `metrics, result` 和序列化字段 | 报告中心 |
| `GET` | `/api/forecast-runs/{run_id}` | 登录 | 实验编号 | 单条记录含 `kind, title, parent_id, config, metrics, result, status, summary_only, can_rerun`，结果按类型存入 `result.comparison` 或 `result.research` | 报告中心 |
| `GET` | `/api/forecast-runs/{run_id}/export.xlsx` | 登录 | 实验编号 | 从已存实验导出 Excel，含完整快照分片 | 报告中心、多模型对比 |
| `GET` | `/api/forecast-runs/{run_id}/report.md` | 登录 | 实验编号 | 从已存实验导出 Markdown | 报告中心、多模型对比 |
| `POST` | `/api/forecast-runs/{run_id}/rerun` | 分析 | 本人或管理员可见的实验编号，无请求体 | `id, saved`。用冻结输入重跑并生成私有子记录，输入不全或摘要不符返回 `409` | 报告中心 |
| `PATCH` | `/api/admin/forecast-runs/{run_id}/publish` | 管理 | JSON `published` 布尔值，传 `false` 撤回 | `id, status`，状态为 `published` 或 `private` | 报告中心 |

车型和执行人支持子串匹配。能源类型、记录算法、版本按值匹配，版本可用 `baseline`、`extended` 或完整名称。日期采用北京时间 `YYYY-MM-DD`，含首尾两天。`kind` 可选 `compare`、`rolling`、`battery`。页码从 1 开始，每页最多 200 条，管理员默认 200 条，其余默认 100 条。`compact=true` 省略完整结果及原始 JSON 字段，详情按需另取。参见[实验记录和报告说明](实验记录和报告说明.md)。

若列表条目标有 `integrity_error=true`，服务端已隐藏该条记录的结果。查看详情、下载、重跑和发布都会返回 `409`，管理员仍可撤回发布。

## 数据资产与研究补证

| 方法 | 路径 | 权限 | 输入 | 主要输出 | 主要调用页面 |
|---|---|---|---|---|---|
| `GET` | `/api/datasets` | 分析 | 无 | `items, system_assets, active_sources, source_categories, note` | 数据资产 |
| `GET` | `/api/datasets/{dataset_id}` | 分析 | 归档编号 | `source_type, version, time_range, columns, sha256, quality_report, usage_scope` 等 | 数据资产 |
| `POST` | `/api/datasets/upload` | 分析 | multipart 字段 `file`，CSV 或 XLSX，不超过 50 MiB | `id, filename, rows, sha256, source_type, status, usage_note`。同一上传人重复提交相同教师模板时复用已归档记录 | 数据资产 |
| `PATCH` | `/api/admin/datasets/{dataset_id}/review` | 管理 | JSON `decision`，兼容 `action`，取 `approve` 或 `reject` | `id, status, source_type, note` | 数据资产 |
| `DELETE` | `/api/datasets/{dataset_id}` | 管理 | 归档编号 | `deleted` 对应被删除的归档编号 | 数据资产 |
| `GET` | `/api/research/overview` | 分析 | 可选正整数 `release_id`，缺省使用内置补证包 | `books, version, release_id, releases, supplement_count, digest, checked, methods`，含车系核对或电池月份 | 教师数据与需求预测 |
| `POST` | `/api/research/rolling` | 分析 | JSON `book, release_id, save, gate`，`gate=0.25`，范围 0–1 | `id, series, metrics, scores, details, later, reference, events, checks, protocol` | 教师数据与需求预测 |
| `POST` | `/api/research/battery` | 分析 | JSON `book, release_id, save`，可选 `cutoff` 和 `information_date`（YYYY-MM-DD），`horizon=6` 为 1–12，`method=3` 为 0–3，`change=0` 为 −100 至 200 | `id, series, metrics, scores, details, later, vehicles, protocol` | 教师数据与需求预测 |
| `POST` | `/api/research/sync` | 管理 | 无 | `id, release_id, inserted, message`。校验内置补证包并按摘要归档 | 教师数据与需求预测 |
| `POST` | `/api/research/collect` | 管理 | JSON `domain, month, url`，可选正整数 `base_id`。领域为 `industry`、`battery` 或 `structure`，限支持的公开页面 | `id, release_id, message, items`。新增补证版本，使用时显式选择 | 教师数据与需求预测 |

两种研究计算均要求 `book` 为概览中对应模板的 `key`（64 位小写十六进制摘要）。`release_id` 可选，默认 `save=false` 时 `id` 为空，传 `true` 时直接生成报告编号。研究月份格式为 `YYYY-MM`。电池概览返回可用的 `cutoffs`，信息日另按月报发布时间限制最终训练区间，未知日期按次月末推定。电池算法编号依次为上月值、上年同月、近三月均值、近十二月阻尼趋势。`change` 是乘用车销量变化百分比。教师数据和补证包不覆盖市场主表。

## 更新中心、调度与运行状态

| 方法 | 路径 | 权限 | 输入 | 主要输出 | 主要调用页面 |
|---|---|---|---|---|---|
| `GET` | `/api/update-center/summary` | 管理 | 无 | `config, parameters, gate, source, items, jobs, next_capture, policy, busy, current, versions`，兼容新字段 `snapshots, runs, october, may, autohome` | 任务与运行监控、历史年款核验 |
| `GET` | `/api/update-center/system-status` | 管理 | 无 | `api_health, sqlite_connected, schema_version, disk_free_bytes, backup_count, latest_backup, busy, scheduler, active_data_version, recent_tasks, recent_errors` | 任务与运行监控 |
| `GET` | `/api/update-center/tasks/{task_id}` | 管理 | 任务编号 | `task, related_snapshots, retry_attempts_logged, retry_logs, supported_actions` | 任务与运行监控、历史年款核验 |
| `POST` | `/api/update-center/tasks/{task_id}/retry` | 管理 | 历史任务编号 | `id, kind, retried_from`。创建新任务，原任务运行中返回 `409` | 任务与运行监控、历史年款核验 |
| `POST` | `/api/update-center/run/{kind}` | 管理 | `kind` 取 `verify, next, both, specs, catalog, sweep, full, transfer` 之一。可选 `sid` 仅供 `specs`，`limit=8`，范围 1–50 | `id`，已有运行任务时返回 `409` | 任务与运行监控、历史年款核验 |
| `POST` | `/api/update-center/stop-sweep` | 管理 | 无 | `message`。请求在当前页面完成后停止，无可停止的批次时返回 `409` | 任务与运行监控、历史年款核验 |
| `PATCH` | `/api/update-center/schedule` | 管理 | JSON `enabled` 布尔值、`hours` 整数，范围 24–8760 | `enabled, hours, next_run_iso` | 任务与运行监控 |
| `GET` | `/api/update-center/compare.csv` | 管理 | `mode=rank`，另可选 `model, release` | 按排名、车系或复核口径导出 CSV | 任务与运行监控 |
| `GET` | `/api/update-center/snapshots/{idx}` | 管理 | 销量快照编号，`fmt=csv` 或 `json` | 月度 CSV 或完整 JSON 快照 | 任务与运行监控 |

动态任务地址展开后，`POST /api/update-center/run/full` 执行全量核验，`POST /api/update-center/run/transfer` 投递在售快照，`POST /api/update-center/run/specs?sid=123&limit=1` 指定车系。三者共用同一项路由和管理员权限。

## 车型配置、历史核验与导出

| 方法 | 路径 | 权限 | 输入 | 主要输出 | 主要调用页面 |
|---|---|---|---|---|---|
| `GET` | `/api/update-center/autohome/search` | 管理 | 可选 `q` | 最多 40 条车系数组，含 `sid, name, brand, maker, price` | 任务与运行监控 · 在售车系 |
| `GET` | `/api/update-center/autohome/summary` | 管理 | 可选 `q, status`，`page=1, size=12`，每页最多 100 条 | `items, filtered, page, size, approved_specs` | 任务与运行监控 · 在售车系 |
| `GET` | `/api/update-center/autohome/pages/{idx}` | 管理 | 车型页面编号 | `id, sid, url, sha256, at, status, items`，含逐字段核验结果 | 任务与运行监控 · 在售车系 |
| `GET` | `/api/update-center/autohome/export` | 管理 | `scope=validated`，另可选 `approved, captured, page`。单页按 `idx`，兼容 `page_id` | `autohome_{scope}.csv` | 任务与运行监控 · 在售车系 |
| `GET` | `/api/update-center/history` | 管理 | 无 | `data, baseline, files, bundled, resume` | 历史年款核验 |
| `GET` | `/api/update-center/history/clean` | 管理 | 无 | 汽车之家清洗主表 CSV | 历史年款核验 |
| `GET` | `/api/update-center/history/file/{idx}` | 管理 | `idx=-1` 为 HTML 报告，其余按历史接口 `files` 从 0 索引 | 对应核验文件 | 历史年款核验 |
| `GET` | `/api/update-center/history.csv` | 管理 | 无 | `validated_history.csv`，原始基线与已通过的新增月份 | 任务与运行监控 |
| `GET` | `/api/update-center/nev-history.csv` | 管理 | 无 | `nev_history.csv`，新能源筛选保留原榜排名 | 任务与运行监控 |
| `GET` | `/api/update-center/historical-groups.csv` | 管理 | 无 | `historical_groups.csv`，历史分组核验 | 任务与运行监控 |
| `GET` | `/api/update-center/high-sales.csv` | 管理 | 无 | `high_sales.csv`，高值核验 | 任务与运行监控 |
| `GET` | `/api/update-center/six-models.csv` | 管理 | 无 | `six_models.csv`，六车型逐月核验 | 任务与运行监控 |
| `GET` | `/api/update-center/audited-sales.csv` | 管理 | 无 | `audited_sales.csv`，销量复核明细 | 任务与运行监控 |

业务路由主要位于 `backend/api/routers/`。更新中心还有部分直接注册在 `backend/update_center.py`、`backend/spec_center.py` 和 `backend/full_api.py`。维护清单时应同时检查应用工厂、静态挂载、路由权限依赖和数据行访问范围，避免只扫描单个入口模块。
