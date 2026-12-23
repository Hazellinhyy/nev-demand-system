-- 0004_add_version_and_task_metadata.sql
-- 为 forecast_runs 增量补齐数据版本、参数版本与运行配置快照；为 ev_runs 增量补齐任务进度步骤、结果摘要与错误详情。

ALTER TABLE forecast_runs ADD COLUMN data_version TEXT;
ALTER TABLE forecast_runs ADD COLUMN spec_revision TEXT;
ALTER TABLE forecast_runs ADD COLUMN config_json TEXT;

ALTER TABLE ev_runs ADD COLUMN progress_step TEXT;
ALTER TABLE ev_runs ADD COLUMN result_summary TEXT;
ALTER TABLE ev_runs ADD COLUMN error_detail TEXT;
