-- 0001_initial_schema.sql
-- 基线表结构：与系统原有 10 张核心及采集表完全一致，采用幂等建表语句确保旧库与新库均可安全执行。

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'analyst',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires_at TEXT NOT NULL,
    FOREIGN KEY(user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS datasets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    original_name TEXT NOT NULL,
    stored_name TEXT NOT NULL,
    file_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    uploaded_by INTEGER NOT NULL,
    uploaded_at TEXT NOT NULL,
    row_count INTEGER,
    status TEXT NOT NULL DEFAULT '待校验'
);

CREATE TABLE IF NOT EXISTS forecast_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    vehicle TEXT NOT NULL,
    energy_type TEXT,
    horizon INTEGER NOT NULL,
    algorithm TEXT NOT NULL,
    metrics_json TEXT,
    result_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'private',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ev_snapshots (
    id INTEGER PRIMARY KEY,
    month TEXT,
    state TEXT,
    origin TEXT,
    created TEXT,
    body TEXT,
    reviewer TEXT,
    reviewed TEXT,
    note TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS ev_auto_unique ON ev_snapshots(month) WHERE state='已入库';

CREATE TABLE IF NOT EXISTS ev_runs (
    id INTEGER PRIMARY KEY,
    kind TEXT,
    actor TEXT,
    started TEXT,
    state TEXT,
    message TEXT,
    finished TEXT
);

CREATE TABLE IF NOT EXISTS ev_config (
    id INTEGER PRIMARY KEY,
    enabled INTEGER,
    hours INTEGER,
    next_run REAL,
    october INTEGER,
    may INTEGER,
    imported INTEGER DEFAULT 0
);

INSERT OR IGNORE INTO ev_config VALUES(1, 0, 24, 0, NULL, NULL, 0);

CREATE TABLE IF NOT EXISTS ah_catalog (
    sid TEXT PRIMARY KEY,
    name TEXT,
    brand TEXT,
    maker TEXT,
    price TEXT,
    checked TEXT,
    problem TEXT
);

CREATE TABLE IF NOT EXISTS ah_pages (
    id INTEGER PRIMARY KEY,
    sid TEXT,
    name TEXT,
    ts TEXT,
    n INTEGER,
    added INTEGER,
    matched INTEGER,
    issue INTEGER,
    fingerprint TEXT,
    body TEXT,
    actor TEXT,
    status TEXT,
    reviewer TEXT,
    reviewed TEXT,
    note TEXT
);

CREATE INDEX IF NOT EXISTS ah_page_idx ON ah_pages(sid, id);

CREATE TABLE IF NOT EXISTS ah_active (
    specid TEXT PRIMARY KEY,
    sid TEXT,
    identity TEXT UNIQUE,
    record TEXT,
    ref INTEGER
);

CREATE TABLE IF NOT EXISTS ah_meta (
    id INTEGER PRIMARY KEY,
    synced TEXT,
    seeded INTEGER
);

INSERT OR IGNORE INTO ah_meta VALUES(1, '', 0);
