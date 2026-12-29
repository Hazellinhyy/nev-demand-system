# SQLite 数据字典与实库核验

**审计基线**　2026-12-28，提交 `28905c09c967c94ced15864c610d9b5c315ad17a3cf5185a0731349761beeacb`。本次读取本机文件，未启动应用，未向原库执行迁移、发布或恢复。库文件及其备份由 [.gitignore](../../.gitignore) 排除。重新克隆可重建结构与种子数据，不能据此重建本机的用户、会话或历史实验。

## 1. 范围与结论

两套现存运行库的结构一致。每库有 **14 张业务表、1 张迁移登记表、1 张 SQLite 内部表**，共 132 列，其中业务表 126 列。另有 18 个索引、4 条物理外键，无视图和触发器。SQLite 3.50.4 下两库的 `integrity_check` 均只返回 `ok`，`foreign_key_check` 均返回 0 行。两库 `user_version` 均为 0，实际版本依据 `schema_migrations` 判断。

|环境与文件|字节|本次读取 SHA-256|
|---|---:|---|
|local · `data/system.db`|88,961,024|`d8a31a325a7ff86df129c1ea660c230548cfd5a36e7015c21640088ac76ed2ba`|
|demo · `data/runtime/demo/system.db`|89,886,720|`410ed10166a3b6947472b4a2f130d77ceaff2a6cfa014032fea578b225bab01d`|

[路径配置](../../backend/core/config.py) 将 local 指向 `data`，其他环境默认指向 `data/runtime/<profile>`。也可用 `NEV_DB_FILE` 等变量覆盖路径。本次未在默认位置找到 dev、showcase 运行库。两列统计彼此独立，不能相加。会话行数包括尚未清理的过期记录，无法据此判断在线人数。

### 实际行数

|表|用途|列数|local 行|demo 行|
|---|---|---:|---:|---:|
|`users`|账号与固定角色|10|1|4|
|`sessions`|登录会话|3|1|0|
|`audit_logs`|操作审计|9|1|14|
|`datasets`|上传文件登记|14|0|0|
|`ev_config`|采集计划与核验快照指针|9|1|1|
|`ev_runs`|采集与补证任务|16|0|1|
|`ev_snapshots`|销量榜单快照|10|7|9|
|`ah_catalog`|汽车之家车系目录|7|7,277|7,277|
|`ah_pages`|汽车之家配置页快照|16|1,462|1,462|
|`ah_active`|在售增量配置|5|13,213|13,213|
|`ah_meta`|参数初始化状态|3|1|1|
|`research_sources`|研究补采原始参数|5|0|0|
|`research_releases`|研究补证批次|6|0|0|
|`forecast_runs`|实验与预测归档|13|0|3|
|`schema_migrations`|迁移登记|4|8|8|
|`sqlite_sequence`|SQLite 内部计数器|2|2|3|

### 迁移和备份

- [迁移器](../../backend/db/migrator.py) 单独建立 `schema_migrations`，再按文件名顺序对每个新版本使用 `BEGIN IMMEDIATE`。旧列按列名跳过，旧角色 `user` 映射为 `viewer`。已登记版本直接跳过，运行时不会自动比对历史 SQL 摘要。本次另行核对，两库的 8 份登记摘要均与当前脚本一致。
- 用空 `:memory:` 数据库实际执行两次 `run_migrations`，第一次应用 8 份脚本，第二次返回空列表。将新库与两份实库的列、默认值、主键、索引、外键和去空白的建表建索引 SQL 逐项比较，差异均为 0。`0001` 文件注释写 10 张，实际建 11 张，另有后续审计和研究表。
- [连接工厂](../../backend/core/database.py) 设 `foreign_keys=ON`、`busy_timeout=5000` 毫秒，并在上下文退出时提交或回滚并关闭连接。外键检查开关依连接生效。归档 JSON 语义、业务引用与发布条件由应用处理。
- `data/backups` 中 2 个备份包、`data/runtime/demo/backups` 中 7 个备份包。按迁移终版分布为无登记表 1、0006 有 1、0007 有 3、0008 有 4。逐份数据库完整性检查均通过、外键异常均为 0，`verify_backup_bundle` 对 1 份 v1 和 8 份 v2 清单均校验通过。本次没有执行实际恢复。V2 包覆盖数据库及 uploads、updates、research 附件，复现还应保留对应提交的 `data/raw` 和 `evidence`。

|登记脚本|主要内容|两库校验和前 12 位|
|---|---|---|
|[`0001_initial_schema.sql`](../../backend/db/migrations/0001_initial_schema.sql)|初始 11 张表|`176617ebcef1`|
|[`0002_add_audit_log.sql`](../../backend/db/migrations/0002_add_audit_log.sql)|操作审计|`f7d9db048f79`|
|[`0003_add_dataset_digest.sql`](../../backend/db/migrations/0003_add_dataset_digest.sql)|上传摘要及审核|`e9193aa5aaf0`|
|[`0004_add_version_and_task_metadata.sql`](../../backend/db/migrations/0004_add_version_and_task_metadata.sql)|实验版本与任务详情|`07c81c31aa0f`|
|[`0005_research.sql`](../../backend/db/migrations/0005_research.sql)|研究补证|`db2d18b53059`|
|[`0006_task_provenance.sql`](../../backend/db/migrations/0006_task_provenance.sql)|来源任务关系与进度|`7deca574dd9d`|
|[`0007_user_access.sql`](../../backend/db/migrations/0007_user_access.sql)|账号修订、首登改密和查询索引|`848216eeaaa7`|
|[`0008_update_mode.sql`](../../backend/db/migrations/0008_update_mode.sql)|调度更新模式|`cec46d16e112`|

## 2. 逐字段定义

字段按 `PRAGMA table_xinfo` 返回顺序排列。`PK` 表示主键，`AI` 表示显式 AUTOINCREMENT，`NN` 表示声明 NOT NULL，`UQ` 表示单列唯一约束，`FK` 的目标见第 4 节。空白约束或默认值列以「—」表示。普通 rowid 表的 INTEGER 主键可自动分配，TEXT 主键没有额外补写 NN。`sqlite_sequence` 两列没有声明类型。时间文本包含不同偏移量，跨表比较前应统一时区。

### `users` · 账号与固定角色

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`id`|INTEGER|PK AI|—|账号编号|
|`username`|TEXT|NN UQ|—|登录名|
|`password_hash`|TEXT|NN|—|PBKDF2 派生值|
|`salt`|TEXT|NN|—|每个账号的盐|
|`role`|TEXT|NN|`'analyst'`|权限角色，公开注册固定写 viewer|
|`is_active`|INTEGER|NN|`1`|启用标记|
|`created_at`|TEXT|NN|—|创建时间|
|`last_login_at`|TEXT|—|—|最近成功登录时间|
|`version`|INTEGER|NN `CHECK(version >= 1)`|`1`|账号修订号，用于检测并发变更|
|`must_change_password`|INTEGER|NN `CHECK(must_change_password IN (0,1))`|`0`|首登强制改密标志|

### `sessions` · 登录会话

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`token_hash`|TEXT|PK|—|Bearer 令牌的 SHA-256 摘要|
|`user_id`|INTEGER|NN FK|—|所属账号|
|`expires_at`|TEXT|NN|—|失效时间，默认有效 12 小时|

### `audit_logs` · 操作审计

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`id`|INTEGER|PK AI|—|事件编号|
|`actor_id`|INTEGER|—|—|操作账号，可为空|
|`actor_username`|TEXT|NN|—|操作人名称快照|
|`action`|TEXT|NN|—|动作代码|
|`target_type`|TEXT|NN|—|对象类别|
|`target_id`|TEXT|NN|—|对象标识，按类别解释|
|`result`|TEXT|NN|—|操作结果|
|`detail`|TEXT|—|—|摘要或凭据文本|
|`created_at`|TEXT|NN|—|事件时间|

### `datasets` · 上传文件登记

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`id`|INTEGER|PK AI|—|档案编号|
|`original_name`|TEXT|NN|—|上传文件原名|
|`stored_name`|TEXT|NN|—|落盘文件名|
|`file_type`|TEXT|NN|—|文件格式|
|`size_bytes`|INTEGER|NN|—|字节数|
|`uploaded_by`|INTEGER|NN|—|上传账号|
|`uploaded_at`|TEXT|NN|—|上传时间|
|`row_count`|INTEGER|—|—|解析行数|
|`status`|TEXT|NN|`'待校验'`|校验和审核状态|
|`sha256`|TEXT|—|—|文件内容摘要|
|`source_type`|TEXT|NN|`'上传归档'`|来源类别|
|`columns_json`|TEXT|—|—|表头列名列表|
|`reviewed_by`|TEXT|—|—|审核人名称|
|`reviewed_at`|TEXT|—|—|审核时间|

### `ev_config` · 采集计划与核验快照指针

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`id`|INTEGER|PK|—|计划编号，约定 1|
|`enabled`|INTEGER|—|—|计划启用标志|
|`hours`|INTEGER|—|—|间隔小时|
|`next_run`|REAL|—|—|下次执行时间戳，秒|
|`october`|INTEGER|—|—|2026-10 核验快照编号|
|`may`|INTEGER|—|—|2026-05 重叠月核验快照编号|
|`imported`|INTEGER|—|`0`|随包初始化标记|
|`schedule_version`|INTEGER|NN|`0`|计划修订号，防止重复调度|
|`update_mode`|TEXT|NN `CHECK(update_mode IN ('auto','offline','online'))`|`'auto'`|自动、离线或联网模式|

### `ev_runs` · 采集与补证任务

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`id`|INTEGER|PK|—|任务编号|
|`kind`|TEXT|—|—|任务类型|
|`actor`|TEXT|—|—|操作者或系统来源|
|`started`|TEXT|—|—|启动时间|
|`state`|TEXT|—|—|运行状态|
|`message`|TEXT|—|—|当前消息|
|`finished`|TEXT|—|—|完成时间|
|`progress_step`|TEXT|—|—|进度说明|
|`result_summary`|TEXT|—|—|结果摘要|
|`error_detail`|TEXT|—|—|异常详情|
|`params_json`|TEXT|—|—|原始任务参数|
|`parent_task_id`|INTEGER|FK|—|重试来源任务|
|`trigger_source`|TEXT|—|—|manual、scheduled 或 retry|
|`targets_json`|TEXT|—|—|目标清单|
|`completed_json`|TEXT|—|—|已完成清单|
|`context_json`|TEXT|—|—|执行上下文|

### `ev_snapshots` · 销量榜单快照

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`id`|INTEGER|PK|—|快照编号|
|`month`|TEXT|—|—|榜单月份，YYYY-MM|
|`state`|TEXT|—|—|入库、隔离或核验状态|
|`origin`|TEXT|—|—|随包来源或操作人等|
|`created`|TEXT|—|—|写入时间|
|`body`|TEXT|—|—|榜单行、来源和分页凭据等 JSON|
|`reviewer`|TEXT|—|—|校验方|
|`reviewed`|TEXT|—|—|校验时间|
|`note`|TEXT|—|—|校验说明|
|`task_id`|INTEGER|FK|—|来源任务，可为空|

### `ah_catalog` · 汽车之家车系目录

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`sid`|TEXT|PK|—|来源车系编号|
|`name`|TEXT|—|—|车系名|
|`brand`|TEXT|—|—|品牌|
|`maker`|TEXT|—|—|厂商|
|`price`|TEXT|—|—|目录报价原文|
|`checked`|TEXT|—|—|最后检查时间|
|`problem`|TEXT|—|—|最近采集问题|

### `ah_pages` · 汽车之家配置页快照

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`id`|INTEGER|PK|—|快照编号|
|`sid`|TEXT|—|—|车系编号|
|`name`|TEXT|—|—|车系名|
|`ts`|TEXT|—|—|观察时间|
|`n`|INTEGER|—|—|页内配置数|
|`added`|INTEGER|—|—|入库数，含更新|
|`matched`|INTEGER|—|—|与主表同款数|
|`issue`|INTEGER|—|—|问题配置数|
|`fingerprint`|TEXT|—|—|排序后的配置指纹列表摘要|
|`body`|TEXT|—|—|参数矩阵和抓取凭据 JSON|
|`actor`|TEXT|—|—|采集人或来源|
|`status`|TEXT|—|—|审核状态|
|`reviewer`|TEXT|—|—|校验方|
|`reviewed`|TEXT|—|—|校验时间|
|`note`|TEXT|—|—|结论与问题摘要|
|`task_id`|INTEGER|FK|—|来源任务，可为空|

### `ah_active` · 在售增量配置

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`specid`|TEXT|PK|—|来源配置编号|
|`sid`|TEXT|—|—|车系编号|
|`identity`|TEXT|UQ|—|规范化完整配置名|
|`record`|TEXT|—|—|映射结果、补充字段、时点和指纹 JSON|
|`ref`|INTEGER|—|—|来源配置页编号|

### `ah_meta` · 参数初始化状态

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`id`|INTEGER|PK|—|元数据编号，约定 1|
|`synced`|TEXT|—|—|最近同步目录时间|
|`seeded`|INTEGER|—|—|种子导入版本，当前为 2|

### `research_sources` · 研究补采原始参数

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`task_id`|INTEGER|PK|—|补采任务编号|
|`domain`|TEXT|NN|—|月报口径|
|`month`|TEXT|NN|—|统计月|
|`url`|TEXT|NN|—|来源文章地址|
|`base_id`|INTEGER|—|—|起始补证批次，空值使用随包基准|

### `research_releases` · 研究补证批次

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`id`|INTEGER|PK AI|—|批次编号|
|`digest`|TEXT|NN UQ|—|payload 的 SHA-256 摘要|
|`created`|TEXT|NN|—|归档时间|
|`actor`|TEXT|NN|—|操作人|
|`task_id`|INTEGER|NN|—|归档来源任务|
|`payload`|TEXT|NN|—|独立研究资料 JSON|

### `forecast_runs` · 实验与预测归档

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`id`|INTEGER|PK AI|—|归档编号|
|`user_id`|INTEGER|NN|—|所有者账号|
|`vehicle`|TEXT|NN|—|车型或研究对象|
|`energy_type`|TEXT|—|—|动力筛选口径|
|`horizon`|INTEGER|NN|—|预测月数|
|`algorithm`|TEXT|NN|—|算法或研究方法名称|
|`metrics_json`|TEXT|—|—|评价摘要 JSON|
|`result_json`|TEXT|NN|—|结果快照 JSON|
|`status`|TEXT|NN|`'private'`|公开范围，private 或 published|
|`created_at`|TEXT|NN|—|归档时间|
|`data_version`|TEXT|—|—|数据版本标签|
|`spec_revision`|TEXT|—|—|配置修订标记|
|`config_json`|TEXT|—|—|快照类型、参数、来源和摘要等 JSON|

### `schema_migrations` · 迁移登记

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`version`|TEXT|PK|—|四位版本号|
|`name`|TEXT|NN|—|脚本文件名|
|`checksum`|TEXT|NN|—|脚本原始字节 SHA-256|
|`applied_at`|TEXT|NN|—|UTC 执行时间|

### `sqlite_sequence` · SQLite 内部计数器

|字段|声明类型|约束|默认值|含义|
|---|---|---|---|---|
|`name`|—|—|—|使用 AUTOINCREMENT 的表名|
|`seq`|—|—|—|已分配的自增序号记录|

## 3. 索引清单

共 11 个显式索引和 7 个自动索引。列按键顺序列出，未写方向均为升序。INTEGER 主键使用 rowid，无独立索引记录。`ev_auto_unique` 只约束已入库行，同月仍能保留多次对照或空榜快照。

|表|索引|键列|类型与条件|
|---|---|---|---|
|`users`|`users_access`|`role, is_active, id`|普通|
|`users`|`sqlite_autoindex_users_1`|`username`|唯一约束自动索引|
|`sessions`|`sessions_by_user`|`user_id`|普通|
|`sessions`|`sqlite_autoindex_sessions_1`|`token_hash`|主键自动索引|
|`audit_logs`|`audit_by_action`|`action, created_at DESC, id DESC`|普通|
|`audit_logs`|`audit_by_target`|`target_type, target_id, created_at DESC, id DESC`|普通|
|`audit_logs`|`idx_audit_logs_created_at`|`created_at DESC, id DESC`|普通|
|`datasets`|`idx_research_dataset_hash`|`uploaded_by, sha256`|普通|
|`ev_runs`|`ev_runs_parent_task`|`parent_task_id`|普通|
|`ev_snapshots`|`ev_snapshots_task`|`task_id, id`|普通|
|`ev_snapshots`|`ev_auto_unique`|`month`|唯一，仅 `state='已入库'`|
|`ah_catalog`|`sqlite_autoindex_ah_catalog_1`|`sid`|主键自动索引|
|`ah_pages`|`ah_pages_task`|`task_id, id`|普通|
|`ah_pages`|`ah_page_idx`|`sid, id`|普通|
|`ah_active`|`sqlite_autoindex_ah_active_2`|`identity`|唯一约束自动索引|
|`ah_active`|`sqlite_autoindex_ah_active_1`|`specid`|主键自动索引|
|`research_releases`|`sqlite_autoindex_research_releases_1`|`digest`|唯一约束自动索引|
|`schema_migrations`|`sqlite_autoindex_schema_migrations_1`|`version`|主键自动索引|

## 4. 约束与业务关系

### 数据库强制约束

以下四条外键的 ON UPDATE 和 ON DELETE 均为 NO ACTION。任务外键在 `0006` 引入，允许历史行保留空值。

|子表字段|父表字段|用途|
|---|---|---|
|`sessions.user_id`|`users.id`|账号可有多个会话|
|`ev_runs.parent_task_id`|`ev_runs.id`|一次原任务可有多次重试|
|`ev_snapshots.task_id`|`ev_runs.id`|一次采集可产生多个月榜快照|
|`ah_pages.task_id`|`ev_runs.id`|一次采集可产生多个车系参数页|

### 应用维护的引用

|引用方向|实测与约束边界|代码依据|
|---|---|---|
|`forecast_runs.user_id` → `users.id`，`config_json.parent_id` → 原实验|demo 三份均有账号，父实验编号均空。列表内连接账号，父实验入口单独校验可见性。|[实验仓储](../../backend/repositories/experiment_repository.py)|
|`datasets.uploaded_by` → `users.id`，`stored_name` → 上传目录文件|两库均无上传行，不能据此验证实际上传文件匹配。存储名无唯一约束，删除前检查其他引用。|[数据集仓储](../../backend/repositories/dataset_repository.py)|
|`audit_logs.actor_id` → `users.id`，`target_type + target_id` → 对应业务对象|local 操作账号编号为空的日志 1 条，demo 非空编号 13 条均有账号。操作人和审核人名称可仅作历史文本。|[账号仓储](../../backend/repositories/user_repository.py)|
|`ev_config.october / may` → `ev_snapshots.id`|local 指向 6、1，demo 指向 8、9，均存在。计划和 `ah_meta` 各一行，单例依赖应用约定。|[销量快照](../../backend/repositories/snapshot_repository.py) · [调度](../../backend/repositories/task_repository.py)|
|`ah_pages.sid`、`ah_active.sid` → `ah_catalog.sid`，`ah_active.ref` → `ah_pages.id`|两库分别核对，缺失目录、缺失引用页、页与配置的车系不符均为 0。|[配置仓储](../../backend/repositories/spec_repository.py)|
|`research_sources.task_id`、`research_releases.task_id` → `ev_runs.id`，`research_sources.base_id` → `research_releases.id`|两库均无上述来源和批次行。补采原始参数每个任务至多一条，批次按内容摘要去重。|[研究仓储](../../backend/repositories/research_repository.py) · [研究资产](../../backend/services/research_assets.py)|

## 5. 数据核验与解释边界

### 销量版本

[市场服务](../../backend/services/market_service.py) 读取 `data/raw/monthly_vehicle_sales.xlsx` 与 `data/raw/autohome_vehicle_specs.csv` 产生基准版本。[发布服务](../../backend/services/sales_publication.py) 重新核验已入库的连续月份、执行清洗、合并有效配置并重新标注，在内存发布 extended 版本。`datasets` 仅登记上传档案，不能用其行数判断市场样本量。物理库中没有逐行清洗后销量事实表，也没有贯穿销量榜单、车系、配置的统一车型键。

`ev_snapshots.body` 中 `rows` 每行依次为年月、排名、车型、销量（辆）、厂商、报价区间（万元）、车型 ID。逐个调用 [verify_snapshot](../../backend/verification/audit.py) 复核，两库的 6 条和 8 条非空快照分别通过 `row_hashes` 校验，未记录新版逐页可见单元格凭据。各自另有一条 2026-11 的 `unpublished` 空榜。对照样本、空榜不进入新增销量。空榜只能表示本次未取得已发布记录。两库的发布月份一致，按同一份榜单统计如下。

|月|已入库榜单行|全部动力销量（辆）|按原排序逐行比对清洗前后有变化的行|
|---|---:|---:|---:|
|2026-06|601|1,610,812|0|
|2026-07|607|1,466,123|0|
|2026-08|615|1,546,616|1|
|2026-09|624|1,622,904|3|
|2026-10|629|1,647,263|0|
|合计|3,076|7,893,718|4|

[clean_month](../../backend/domain/history_clean.py) 依据归档规则应用差异。变化发生于 8 月第 601 名及 9 月第 401、601、602 名，涉及车型、厂商及报价，逐月行数和总销量不变。新增 3,076 行车型 ID 全空，无法通过来源 ID 直接与汽车之家配置做等值连接。以上是全动力榜单记录，销量仅是需求的代理观测量。新能源统计还需动力筛选。

### 配置与来源

- 两库各 7,277 条车系目录，1,464 条有检查时间，其中 2 条有问题记录。1,462 页各对应一个车系，1,447 页已入库，15 页部分入库，`SUM(n)=13,284`、`SUM(issue)=71`、`SUM(added)=13,213`、`SUM(matched)=0`。在售增量含燃油车型，不能直接当作新能源车型数。每个页面和每条配置均能解析 JSON。
- [project](../../backend/domain/param_data.py) 先校验页面来源和摘要，再将参数矩阵映射为配置记录。`ah_pages.fingerprint` 对排序后的各配置指纹取摘要，`body.sha256` 对页面内容取摘要，二者含义不同。两库各 1,462 页复算页面指纹以及各 13,213 条 `ah_active.record` 复算配置指纹、规范名称，差异均为 0。当前表按配置编号更新，历史证据保存在 `ah_pages.body`，详见 [配置服务](../../backend/services/spec_service.py)。
- 有效增量配置的 `record.at` 从 2026-12-21 17:30:33 至 21:00:21（UTC+8）。上市月、采集时点和预测时点须分开。单凭本批数据无法证明往期预测起点已知当时价格、动力或配置。两库的 1,462 个页面及各 7 条随包销量快照均没有任务编号，demo 另两条对照样本关联任务 1。不得按操作人和时间倒推补填。

### 账号与实验

- 账号角色由应用固定为 admin、analyst、viewer。local 有 1 个管理员，demo 有 2 个管理员、1 个分析员、1 个普通用户，均启用。[公开注册](../../backend/services/auth_service.py) 显式写 viewer，而表默认值为 analyst。数据库没有角色枚举约束，新增写入路径应继续做服务端校验。详细会话处理见 [security.py](../../backend/core/security.py)。
- local 没有实验归档。demo 的 3 条归档均为已发布，`load_archive` 核对快照摘要、配置和指标一致性通过。下表摘录 `config_json` 的时间字段，不能单凭日期断定无信息泄漏。滚动研究中的训练区间指初始训练段。

|demo 编号|类型与对象|初始或固定训练段|归档测试段|预测期（月）|
|---|---|---|---|---:|
|1|rolling · 坦克500新能源|2024-01 至 2025-06|2025-07 至 2026-09|6|
|2|battery · 全国动力电池|2022-01 至 2023-12|2024-01 至 2026-11|6|
|3|compare · Model Y|2021-02 至 2025-10|2025-11 至 2026-10|6|

三份均为 `snapshot_schema=1`，含参数、依赖版本、来源和输入摘要。配置顶层均没有独立验证区间及代码提交标识，`status` 表示公开范围，无法描述训练中或训练失败。后续应保留已有档案并另记每次运行的代码版本、切分、预测起点、状态及失败原因。写入与重跑见 [experiment_service.py](../../backend/services/experiment_service.py)。

## 6. 优先处理的数据库问题

1. 保留基线文件、页面、快照和归档。新增清洗批次、规则版本、逐行前后值、原因和来源指针，验证任一发布版本均可回溯到原件。
2. 建立车型主键、别名、厂商和来源键的关系，支持冲突待核、配置生效区间与实际可知时间。对缺少当时证据的配置做缺失处理并记录原因。
3. 增量迁移前先核对逻辑引用、历史摘要与备份还原。优先验证账号、任务、快照、实验和上传附件的孤立引用，保留允许为空的旧任务来源。`forecast_runs` 当前无二级索引，需在实测数据量和查询计划支持下决定是否新增。

## 7. 只读复核方法

在项目根目录使用已安装项目依赖的 Python 环境。下列片段针对静止、无 SQLite 伴随文件的运行库，若有写入并发应另取一致性副本。实库只读，重建和重复迁移仅发生于内存库。目录下历史备份可分别调用 `backend.db.migrator.verify_backup_bundle` 校验。行数与文件摘要会随正常业务写入改变，需先确认所核对的文件快照。

```python
from contextlib import closing
from pathlib import Path
import hashlib, json, sqlite3
from backend.db.migrator import run_migrations, verify_backup_bundle
from backend.domain.history_clean import clean_month
from backend.domain.param_data import project, key
from backend.collection.oweidata import digest
from backend.repositories.experiment_repository import load_archive
from backend.verification.audit import verify_snapshot

def schema(db):
    return {n: "".join(s.split()).lower() for n, s in db.execute(
        "SELECT name,sql FROM sqlite_master WHERE sql IS NOT NULL")}

with closing(sqlite3.connect(":memory:")) as mem:
    mem.row_factory = sqlite3.Row
    mem.execute("PRAGMA foreign_keys=ON")
    print(run_migrations(mem), run_migrations(mem))
    expected = schema(mem)

for filename in ("data/system.db", "data/runtime/demo/system.db"):
    p = Path(filename).resolve()
    assert not any(Path(str(p) + suffix).exists()
                   for suffix in ("-wal", "-shm", "-journal"))
    print(filename, hashlib.sha256(p.read_bytes()).hexdigest())
    with closing(sqlite3.connect(p.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert schema(db) == expected
        for name, checksum in db.execute("SELECT name,checksum FROM schema_migrations"):
            script = Path("backend/db/migrations") / name
            assert hashlib.sha256(script.read_bytes()).hexdigest() == checksum
        for table, in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            print(table, db.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0])
            for pragma in ("table_xinfo", "index_list", "foreign_key_list"):
                print(pragma, db.execute(f'PRAGMA {pragma}("{table}")').fetchall())
            for idx in db.execute(f'PRAGMA index_list("{table}")'):
                print(idx[1], db.execute(f'PRAGMA index_xinfo("{idx[1]}")').fetchall())
        for month, state, body in db.execute("SELECT month,state,body FROM ev_snapshots ORDER BY id"):
            snap = json.loads(body)
            print(month, state, verify_snapshot(snap, month)["status"])
            if state == "已入库":
                rows = snap["rows"]
                clean = clean_month(rows)
                print(len(rows), sum(r[3] for r in rows), sum(not r[6] for r in rows),
                      sum(a != b for a, b in zip(rows, clean, strict=True)))
                assert sum(r[3] for r in rows) == sum(r[3] for r in clean)
        for fingerprint, body in db.execute("SELECT fingerprint,body FROM ah_pages"):
            records = project(json.loads(body))
            assert digest(sorted(r["fingerprint"] for r in records)) == fingerprint
        for sid, code, name, record in db.execute("SELECT sid,specid,identity,record FROM ah_active"):
            r = json.loads(record)
            assert digest([sid, code, r["fields"]]) == r["fingerprint"]
            assert key(r["fields"]["车型"]) == name
        assert not db.execute("""
            SELECT 1 FROM ah_active a LEFT JOIN ah_pages p ON p.id=a.ref
            WHERE p.id IS NULL OR p.sid IS NOT a.sid
        """).fetchone()
        db.row_factory = sqlite3.Row
        for row in db.execute("SELECT * FROM forecast_runs"):
            _, config, _ = load_archive(dict(row))
            print(row["id"], config.get("kind"), row["status"])

for p in sorted(Path("data").rglob("backups/*/system.db")):
    manifest = verify_backup_bundle(p.parent)
    print(p.parent.name, manifest.get("format_version", 1))
```
