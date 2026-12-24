-- 旧任务没有可靠的参数和快照归属，保留 NULL，不按操作人或时间推断。
ALTER TABLE ev_runs ADD COLUMN params_json TEXT;
ALTER TABLE ev_snapshots ADD COLUMN task_id INTEGER REFERENCES ev_runs(id);
ALTER TABLE ah_pages ADD COLUMN task_id INTEGER REFERENCES ev_runs(id);
CREATE INDEX IF NOT EXISTS ev_snapshots_task ON ev_snapshots(task_id, id);
CREATE INDEX IF NOT EXISTS ah_pages_task ON ah_pages(task_id, id);
ALTER TABLE ev_runs ADD COLUMN parent_task_id INTEGER REFERENCES ev_runs(id);
ALTER TABLE ev_runs ADD COLUMN trigger_source TEXT;
ALTER TABLE ev_runs ADD COLUMN targets_json TEXT;
ALTER TABLE ev_runs ADD COLUMN completed_json TEXT;
ALTER TABLE ev_runs ADD COLUMN context_json TEXT;
CREATE INDEX IF NOT EXISTS ev_runs_parent_task ON ev_runs(parent_task_id);
ALTER TABLE ev_config ADD COLUMN schedule_version INTEGER NOT NULL DEFAULT 0;
