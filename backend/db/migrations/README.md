# SQLite 增量迁移

使用 `python start.py check` 检查当前环境。存在待执行的迁移时，启动器会在升级已有库前创建 `pre_migration` 备份。演示库与开发库请明确传入对应的 `--profile`。升级前后应核对用户、历史实验和上传附件。备份、校验、演练及正式恢复见[运维说明](../../../docs/本机部署与备份恢复.md)。

## 迁移顺序

| 版本号 | 脚本文件 | 说明 |
|---|---|---|
| `0001` | `0001_initial_schema.sql` | 初始 11 张业务与采集表基线（`users`、`sessions`、`datasets`、`forecast_runs`、`ev_snapshots`、`ev_runs`、`ev_config`、`ah_catalog`、`ah_pages`、`ah_active`、`ah_meta`） |
| `0002` | `0002_add_audit_log.sql` | 新增持久化操作审计表 `audit_logs` 及时间倒序索引 |
| `0003` | `0003_add_dataset_digest.sql` | 为 `datasets` 表补齐 `sha256`、`source_type`、`columns_json`、`reviewed_by`、`reviewed_at` |
| `0004` | `0004_add_version_and_task_metadata.sql` | 为 `forecast_runs` 补齐 `data_version`、`spec_revision`、`config_json`，为 `ev_runs` 补齐 `progress_step`、`result_summary`、`error_detail` |
| `0005` | `0005_research.sql` | `research_releases` 保存独立补证批次，`research_sources` 保存补采任务原参数，增加上传者与摘要的联合索引 |
| `0006` | `0006_task_provenance.sql` | 保存任务来源、参数、目标、进度、父任务与计划版本。销量快照和配置页分别按 `task_id` 关联 `ev_runs`，未确认归属的历史行保留 NULL |
| `0007` | `0007_user_access.sql` | 在 `users` 增加最近成功登录时间 `last_login_at`、账号修订号 `version` 和首登改密标志 `must_change_password`，为账号、会话和审计查询添加索引 |
| `0008` | `0008_update_mode.sql` | 在 `ev_config` 增加更新模式 `update_mode`，限 `auto`（自动）、`offline`（离线）、`online`（联网），默认 `auto` |

旧账号默认修订号为 1，首次迁移后最近登录时间为 NULL，表示暂无记录。保留账号 ID、密码、启停、角色和业务归属，已有用户无需强制改密。管理员在页面创建的账号必须先完成改密，公开注册的账号固定为查看者。库中没有启用管理员时，可在本机停服后使用 `python3 start.py init-admin --profile demo` 为演示库创建管理员。按实际环境选择 `local`、`demo` 或 `dev`。

从 `0007` 升级时仅追加一列，保留原有 `enabled`、`hours`、`next_run` 和 `schedule_version`。原先关闭的计划不会因迁移自动开启。旧备份恢复后按顺序补齐迁移。已登记 `0008` 的备份还要检查更新模式字段与计划记录，恢复后沿用保存时的选择。

## 维护规则

[迁移器](../migrator.py)按文件名顺序读取四位版本号的 SQL。每个新版本单独使用 `BEGIN IMMEDIATE`，SQL 和版本记录一起提交。某个版本出错会回滚该版本，已经提交的较早版本仍保留。迁移前请关闭其他写入进程。

`schema_migrations` 保存版本号、文件名、SHA-256 和 UTC 应用时间。执行器按版本跳过已经登记的脚本。后续变更请递增版本号并新增 SQL 文件，保留已发布脚本、业务表、用户数据及原记录编号。旧库已经存在同名字段时，执行器用 `PRAGMA table_info` 检查后跳过对应的新增列语句。兼容处理包括补齐用户启用标记、历史实验状态和将旧角色 `user` 映射为 `viewer`。

在项目根目录的虚拟环境中运行以下用例，使用临时数据库检查升级、重复迁移和恢复后的报告。

```sh
python -m pytest -q tests/test_application.py tests/test_deployment.py tests/test_research_restore.py tests/api/test_permissions.py
```
