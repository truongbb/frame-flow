-- Auto mode is opt-in; an absent settings row means disabled.
CREATE TABLE auto_mode (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    settings_json TEXT NOT NULL,
    state_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);
CREATE TABLE auto_mode_items (
    source_id TEXT PRIMARY KEY REFERENCES source_videos(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('active', 'retry_wait', 'quota_wait', 'needs_human', 'gave_up', 'done')),
    started_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    last_action TEXT,
    detail TEXT,
    fingerprint TEXT,
    guarded_retries INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE INDEX auto_mode_items_status ON auto_mode_items(status);
CREATE TABLE auto_mode_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    project_id TEXT,
    source_id TEXT,
    action TEXT NOT NULL,
    detail TEXT
);
CREATE TABLE auto_mode_connections (
    connection_id TEXT PRIMARY KEY REFERENCES ai_connections(id) ON DELETE CASCADE,
    blocked_until TEXT NOT NULL
);
