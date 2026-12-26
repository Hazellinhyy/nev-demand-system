-- 保留已有计划的启停状态、间隔、下次运行时间和修订号。
ALTER TABLE ev_config ADD COLUMN update_mode TEXT NOT NULL DEFAULT 'auto'
    CHECK(update_mode IN ('auto','offline','online'));
