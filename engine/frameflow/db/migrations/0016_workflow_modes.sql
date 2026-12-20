CREATE TABLE workflow_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
ALTER TABLE source_videos ADD COLUMN workflow_mode TEXT
    CHECK (workflow_mode IS NULL OR workflow_mode IN ('manual', 'ai_review', 'ai_auto'));
ALTER TABLE source_videos ADD COLUMN workflow_note TEXT;
ALTER TABLE source_videos ADD COLUMN workflow_blocked TEXT;
ALTER TABLE ai_runs ADD COLUMN mode TEXT NOT NULL DEFAULT 'manual_tab';
