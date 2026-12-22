# API 兼容性与权限清单（阶段 0）

> 盘点时间：2026-12-22  
> 扫描范围：`backend/main.py`、`backend/update_center.py`、`backend/spec_center.py`、`backend/full_api.py` 全部实际路由装饰器。  
> 全局请求头约定：
> - `Authorization: Bearer <token>`：受保护接口认证凭据（未带或过期返回 `401`，账号停用或角色越权返回 `403`）。
> - `X-NEV-Version: extended`：选择自动更新版数据集（截至 2026-10）；未携带或其它值默认使用 `baseline`（截至 2026-05）。

---

## 1. 页面与市场查询 API（`backend/main.py`）

| 序号 | HTTP 方法 | 路由路径 | 权限要求 | 请求参数 / Body | 响应类型 / 核心字段 | 前端调用位置 |
|---:|---|---|---|---|---|---|
| 1 | `GET` | `/` | 公开 | 无 | `FileResponse(frontend/index.html)` | 浏览器入口 |
| 2 | `GET` | `/static/{path}` | 公开 | 静态文件路径 | `StaticFiles(frontend/)` (`app.js`, `style.css`) | `index.html` |
| 3 | `GET` | `/api/versions` | 公开 | 无 | JSON: `{baseline, extended, approved_specs, spec_revision}` | `loadVersions()` |
| 4 | `GET` | `/api/health` | 公开 | Header: `X-NEV-Version` (可选) | JSON: `{status: "ok", sales_rows, spec_rows, months}` | `start.py` / 监控 |
| 5 | `GET` | `/api/filters` | 公开 | Header: `X-NEV-Version` (可选) | JSON: `{energy_types, makers, months}` | 初始化下拉框 |
| 6 | `GET` | `/api/overview` | 公开 | Query: `energy_type` (可选) | JSON: `{total_sales, vehicle_count, maker_count, latest_month, latest_sales, matched_rows, match_rate, start_month, end_month}` | `loadOverview()` |
| 7 | `GET` | `/api/monthly` | 公开 | Query: `energy_type` (可选) | JSON: `{labels: [...], values: [...]}` | `loadTrend()` |
| 8 | `GET` | `/api/top` | 公开 | Query: `month` (可选), `energy_type` (可选), `limit=10` (1..50) | JSON: `{month, items: [{vehicle, maker, sales, energy_type, price_range}]}` | `loadTop()` |
| 9 | `GET` | `/api/vehicles` | 公开 | Query: `q=""`, `energy_type` (可选), `limit=100` (1..500) | JSON: `{items: [{vehicle, maker, energy_type, total_sales, latest_month, latest_sales}]}` | `loadVehicles()` |
| 10 | `GET` | `/api/energy-distribution` | 公开 | Header: `X-NEV-Version` (可选) | JSON: `{labels: [...], sales: [...], vehicles: [...]}` | `loadEnergy()` |
| 11 | `GET` | `/api/data-quality` | 公开 | Header: `X-NEV-Version` (可选) | JSON: `{sales_rows, sales_months, sales_start, sales_end, sales_vehicles, sales_makers, spec_rows, spec_columns_loaded, energy_matched_rows, multi_rank_groups, energy_match_rate, energy_types, warnings}` | `loadQuality()` |

---

## 2. 预测、算法对比与报告导出 API（`backend/main.py`）

| 序号 | HTTP 方法 | 路由路径 | 权限要求 | 请求参数 / Body | 响应类型 / 核心字段 | 前端调用位置 |
|---:|---|---|---|---|---|---|
| 12 | `GET` | `/api/forecast` | `admin`, `analyst` | Query: `vehicle` (必填), `horizon=6` (1..12), `energy_type` (可选) | JSON: `{vehicle, mode, stale, last_observation, as_of, date_note, model, energy_type, history_labels, history_values, observations, forecast_labels, forecast_values, metrics, note}`（末月滞后返回 `409`） | `#forecastBtn` |
| 13 | `GET` | `/api/compare` | `admin`, `analyst` | Query: `vehicle` (必填), `horizon=6` (1..12), `energy_type` (可选) | JSON: `{version, energy_type, vehicle, horizon, test_months, history_months, history_labels, history_values, observations, mode, stale, last_observation, as_of, date_note, forecast_labels, results: [...8算法], best_by_rmse, protocol}` | `#compareBtn` |
| 14 | `POST` | `/api/forecast-runs` | `admin`, `analyst` | Body JSON: `{vehicle, energy_type, horizon, algorithm, metrics, comparison}` | JSON: `{id, saved: true}`（校验版本与时间范围一致性，不一致返回 `409`） | `#saveRunBtn` |
| 15 | `GET` | `/api/forecast-runs` | `admin`, `analyst`, `viewer` | 无（按角色过滤：`admin` 全部，`analyst` 本人，`viewer` 仅 `published`） | JSON: `{items: [{id, user_id, username, vehicle, energy_type, horizon, algorithm, metrics_json, result_json, status, created_at, metrics, result}]}` | `loadRuns()` |
| 16 | `PATCH` | `/api/admin/forecast-runs/{run_id}/publish` | `admin` | Path: `run_id`; Body JSON: `{published: bool}` | JSON: `{id, status: "published" \| "private"}` | `publishRun()` |
| 17 | `GET` | `/api/experiment/export.xlsx` | `admin`, `analyst` | Query: `vehicle` (必填), `horizon=6` (1..12), `energy_type` (可选) | `StreamingResponse` (`.xlsx`，含算法对比、实验条件、回测明细、销量与能源依据、历史数据及可选样本外推/预测月份表) | `#exportXlsxBtn` |
| 18 | `GET` | `/api/experiment/report.md` | `admin`, `analyst` | Query: `vehicle` (必填), `horizon=6` (1..12), `energy_type` (可选) | `StreamingResponse` (`text/markdown; charset=utf-8`，带 UTF-8 BOM) | `#exportMdBtn` |

---

## 3. 认证、用户管理与数据集归档 API（`backend/main.py`）

| 序号 | HTTP 方法 | 路由路径 | 权限要求 | 请求参数 / Body | 响应类型 / 核心字段 | 前端调用位置 |
|---:|---|---|---|---|---|---|
| 19 | `POST` | `/api/auth/register` | 公开 | Body JSON: `{username, password}` | JSON: `{created: true, role, user_id, message}`（首用户 `admin`，后续默认 `viewer`） | `#authSubmit` |
| 20 | `POST` | `/api/auth/login` | 公开 | Body JSON: `{username, password}` | JSON: `{token, expires_at, user: {id, username, role}}` | `#authSubmit` |
| 21 | `GET` | `/api/auth/me` | 登录用户 (`current_user`) | Header: `Authorization` | JSON: `{id, username, role}` | `checkSession()` |
| 22 | `POST` | `/api/auth/logout` | 公开（带 Token 则销毁会话） | Header: `Authorization` (可选) | JSON: `{logged_out: true}` | `#logoutBtn` |
| 23 | `GET` | `/api/admin/users` | `admin` | 无 | JSON: `{items: [{id, username, role, is_active, created_at}], roles: ["admin", "analyst", "viewer"]}` | `loadUsers()` |
| 24 | `PATCH` | `/api/admin/users/{user_id}` | `admin` | Path: `user_id`; Body JSON: `{role, is_active}` | JSON: `{id, role, is_active}`（保护当前登录管理员及最后一名启用管理员） | `saveUser()` / `toggleUser()` |
| 25 | `GET` | `/api/datasets` | `admin`, `analyst` | 无（`admin` 看全部，`analyst` 看本人或 `已审核通过`） | JSON: `{items: [...], active_sources, note}` | `loadDatasets()` |
| 26 | `POST` | `/api/datasets/upload` | `admin`, `analyst` | Multipart `file` (`.csv` / `.xlsx`，<= 50MB) | JSON: `{id, filename, rows, status: "待审核"}` | `#uploadBtn` |
| 27 | `PATCH` | `/api/admin/datasets/{dataset_id}/review` | `admin` | Path: `dataset_id`; Body JSON: `{decision: "approve" \| "reject"}` | JSON: `{id, status, note}` | `reviewDataset()` |
| 28 | `DELETE` | `/api/datasets/{dataset_id}` | `admin` | Path: `dataset_id` | JSON: `{deleted: dataset_id}` | `deleteDataset()` |

---

## 4. 数据更新中心与历史核验 API（`backend/update_center.py`、`backend/spec_center.py`、`backend/full_api.py`）

> 以下接口全部强制要求 **`admin`（系统管理员）** 权限。

| 序号 | HTTP 方法 | 路由路径 | 所在文件 | 请求参数 / Body | 响应类型 / 核心字段 | 前端调用位置 |
|---:|---|---|---|---|---|---|
| 29 | `GET` | `/api/update-center/summary` | `update_center.py` | 无 | JSON: `{config, parameters, gate, source, items, jobs, next_capture, policy, busy, current, versions}` | `loadUpdateCenter()` |
| 30 | `GET` | `/api/update-center/compare.csv` | `update_center.py` | Query: `mode="rank"` (`rank` \| `model` \| `release`) | CSV 下载 (`may_by_rank.csv` / `may_by_model.csv` / `may_review.csv`) | `#rankDiff` / `#modelDiff` / `#releaseDiff` |
| 31 | `GET` | `/api/update-center/snapshots/{idx}` | `update_center.py` | Path: `idx`; Query: `fmt="csv"` (`csv` \| `json`) | CSV 下载 (`{month}.csv`) 或 JSON 快照详情 | `getSnap()` |
| 32 | `POST` | `/api/update-center/run/{kind}` | `update_center.py` | Path: `kind` (`verify`\|`next`\|`both`\|`specs`\|`catalog`\|`sweep`\|`full`\|`transfer`); Query: `sid` (可选), `limit=8` (1..50) | JSON: `{id: job_id}`（若任务进行中返回 `409`） | `launchJob()` |
| 33 | `POST` | `/api/update-center/stop-sweep` | `update_center.py` | 无 | JSON: `{message}`（无运行中 `sweep`/`full` 时返回 `409`） | `#stopSweep` |
| 34 | `PATCH` | `/api/update-center/schedule` | `update_center.py` | Body JSON: `{enabled: bool, hours: int (24..8760)}` | JSON: `{enabled, hours}` | `#scheduleBtn` |
| 35 | `GET` | `/api/update-center/history.csv` | `update_center.py` | 无 | CSV 下载 (`validated_history.csv`，71,717 行 × 7 列) | `#exportHistory` |
| 36 | `GET` | `/api/update-center/nev-history.csv` | `update_center.py` | 无 | CSV 下载 (`nev_history.csv`，17,014 行 × 7 列) | `#exportNev` |
| 37 | `GET` | `/api/update-center/historical-groups.csv` | `update_center.py` | 无 | CSV 下载 (`historical_groups.csv`，53 组核验明细) | `#exportGroups` |
| 38 | `GET` | `/api/update-center/high-sales.csv` | `update_center.py` | 无 | CSV 下载 (`high_sales.csv`，45 条高值核验) | `#exportHigh` |
| 39 | `GET` | `/api/update-center/six-models.csv` | `update_center.py` | 无 | CSV 下载 (`six_models.csv`，122 条六车型逐月核验) | `#exportSix` |
| 40 | `GET` | `/api/update-center/audited-sales.csv` | `update_center.py` | 无 | CSV 下载 (`audited_sales.csv`，143 条全部销量复核明细) | `#exportAudited` |
| 41 | `GET` | `/api/update-center/autohome/search` | `spec_center.py` | Query: `q=""` | JSON Array: `[{sid, name, brand, maker, price}]` (最多 40 条) | `#findCar` |
| 42 | `GET` | `/api/update-center/autohome/pages/{idx}` | `spec_center.py` | Path: `idx` | JSON: `{url, sha256, at, status, items: [...逐字段比对]}` | `showCar()` |
| 43 | `GET` | `/api/update-center/autohome/export` | `spec_center.py` | Query: `scope="validated"` (`validated`\|`approved`\|`captured`\|`page`), `idx=0` | CSV 下载 (`autohome_{scope}.csv`，GB18030 编码，1,689 列) | `#exportCars` / `#downloadCars` / `getCar()` |
| 44 | `GET` | `/api/update-center/history` | `full_api.py` | 无 | JSON: `{data, baseline, files, bundled, resume}` | `renderHistory()` |
| 45 | `GET` | `/api/update-center/history/clean` | `full_api.py` | 无 | 文件下载 (`汽车之家_清洗主表.csv`，GB18030) | `#getClean` |
| 46 | `GET` | `/api/update-center/history/file/{idx}` | `full_api.py` | Path: `idx` (`-1` 为 HTML 报告，`0..20` 为核验 CSV/JSON) | `FileResponse` 下载对应核验材料 | `#showHistory` / `#historyExport` |
