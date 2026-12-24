-- 不同发布批次独立保留，研究快照不参与原销量版本选择。
CREATE TABLE IF NOT EXISTS research_releases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    digest TEXT NOT NULL UNIQUE,
    created TEXT NOT NULL,
    actor TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_research_dataset_hash ON datasets(uploaded_by,sha256);
CREATE TABLE IF NOT EXISTS research_sources (
    task_id INTEGER PRIMARY KEY,
    domain TEXT NOT NULL,
    month TEXT NOT NULL,
    url TEXT NOT NULL,
    base_id INTEGER
);
