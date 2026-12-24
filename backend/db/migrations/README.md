# SQLite 增量数据库迁移说明 (`backend/db/migrations/`)

## 1. 设计目标与铁律

1. **禁止删除或重建业务表与记录 ID**：所有迁移只允许 `CREATE TABLE IF NOT EXISTS`、`CREATE INDEX IF NOT EXISTS`、`ALTER TABLE ... ADD COLUMN` 及非破坏性数据修正，严禁 `DROP TABLE` 或截断 `users`、`sessions`、`datasets`、`forecast_runs`、`ev_snapshots`、`ev_runs`、`ev_config`、`ah_catalog`、`ah_pages`、`ah_active`、`ah_meta`。
2. **版本追踪表 (`schema_migrations`)**：
   - `version` (`TEXT PRIMARY KEY`)：4 位序号（如 `0001`、`0002`）
   - `name` (`TEXT NOT NULL`)：迁移脚本文件名
   - `checksum` (`TEXT NOT NULL`)：迁移脚本 SHA256 摘要
   - `applied_at` (`TEXT NOT NULL`)：UTC ISO-8601 执行时间
3. **原子性与幂等重试**：
   - 每个迁移脚本在独立的 `BEGIN IMMEDIATE` 事务中执行；若中途异常则整批回滚，不会留下半迁移状态。
   - 迁移执行器 (`backend/db/migrator.py`) 会对 `ALTER TABLE <table> ADD COLUMN <col> ...` 自动检查 `PRAGMA table_info(<table>)`，对已存在该列的旧库自动跳过，保证从任意阶段旧库升级或中断重试均 100% 幂等。

## 2. 迁移脚本清单

| 版本号 | 脚本文件 | 说明 |
|---|---|---|
| `0001` | `0001_initial_schema.sql` | 初始 10 张业务与采集表基线（`users`、`sessions`、`datasets`、`forecast_runs`、`ev_snapshots`、`ev_runs`、`ev_config`、`ah_catalog`、`ah_pages`、`ah_active`、`ah_meta`） |
| `0002` | `0002_add_audit_log.sql` | 新增持久化操作审计表 `audit_logs` 及时间倒序索引 |
| `0003` | `0003_add_dataset_digest.sql` | 为 `datasets` 表补齐 `sha256`、`source_type`、`columns_json`、`reviewed_by`、`reviewed_at` |
| `0004` | `0004_add_version_and_task_metadata.sql` | 为 `forecast_runs` 补齐 `data_version`、`spec_revision`、`config_json`；为 `ev_runs` 补齐 `progress_step`、`result_summary`、`error_detail` |
| `0005` | `0005_research.sql` | `research_releases` 保存独立补证批次，`research_sources` 保存补采任务原参数，增加上传者与摘要的联合索引 |

## 3. 备份、迁移与恢复步骤

本地用户请按[运维说明](../../../docs/本机部署与备份恢复.md)停服后执行 `start.py backup`、`verify`、`drill` 和 `restore`。新版备份含数据库、上传归档、更新目录与研究附件。以下为开发调用示例，恢复示例仅在隔离库使用。

### 3.1 备份数据库与上传归档
```python
from backend.db.migrator import create_backup_bundle

manifest = create_backup_bundle()
print(manifest["bundle_dir"], manifest["db_sha256"], manifest["table_counts"])
```

### 3.2 执行增量迁移并核验记录守恒
```python
from backend.db.migrator import run_migrations, get_migration_status

applied = run_migrations()
status = get_migration_status()
print("Applied:", applied, "Current version:", status["current_version"])
```

### 3.3 从备份包恢复并验证
```python
from backend.db.migrator import restore_backup_bundle

restored = restore_backup_bundle(manifest["bundle_dir"])
print("Restored:", restored)
```
