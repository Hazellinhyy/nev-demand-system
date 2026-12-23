-- 0003_add_dataset_digest.sql
-- 为 datasets 表增量补齐文件 SHA256 摘要、来源分类、表头列清单与审核人/时间元数据。

ALTER TABLE datasets ADD COLUMN sha256 TEXT;
ALTER TABLE datasets ADD COLUMN source_type TEXT NOT NULL DEFAULT '上传归档';
ALTER TABLE datasets ADD COLUMN columns_json TEXT;
ALTER TABLE datasets ADD COLUMN reviewed_by TEXT;
ALTER TABLE datasets ADD COLUMN reviewed_at TEXT;
