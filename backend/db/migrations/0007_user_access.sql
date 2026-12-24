-- 保留已有账号的权限和密码。只有管理界面新建的账号需要首次登录改密。
ALTER TABLE users ADD COLUMN last_login_at TEXT;
ALTER TABLE users ADD COLUMN version INTEGER NOT NULL DEFAULT 1 CHECK(version >= 1);
ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0 CHECK(must_change_password IN (0, 1));
CREATE INDEX IF NOT EXISTS users_access ON users(role,is_active,id);
CREATE INDEX IF NOT EXISTS sessions_by_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS audit_by_target ON audit_logs(target_type,target_id,created_at DESC,id DESC);
CREATE INDEX IF NOT EXISTS audit_by_action ON audit_logs(action,created_at DESC,id DESC);
