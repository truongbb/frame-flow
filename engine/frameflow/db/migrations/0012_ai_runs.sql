CREATE TABLE ai_runs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES source_videos(id) ON DELETE CASCADE,
    connection_id TEXT NOT NULL,
    connection_revision INTEGER NOT NULL,
    connection_snapshot TEXT NOT NULL,
    expected_editor_revision INTEGER NOT NULL,
    state TEXT NOT NULL,
    step TEXT NOT NULL,
    turn_count INTEGER NOT NULL DEFAULT 0,
    repair_count INTEGER NOT NULL DEFAULT 0,
    max_turns INTEGER NOT NULL,
    max_repairs INTEGER NOT NULL,
    goal TEXT,
    error_detail TEXT,
    checkpoint TEXT NOT NULL DEFAULT '{}',
    issues TEXT NOT NULL DEFAULT '[]',
    changes TEXT NOT NULL DEFAULT '[]',
    usage TEXT NOT NULL DEFAULT '{}',
    job_id TEXT,
    lease_token TEXT,
    lease_until REAL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX ai_runs_by_source ON ai_runs(project_id, source_id, created_at);
CREATE INDEX ai_runs_runnable ON ai_runs(state, lease_until, updated_at);
CREATE UNIQUE INDEX ai_runs_active_source ON ai_runs(source_id)
WHERE state NOT IN ('completed', 'failed', 'cancelled');

CREATE TABLE ai_content_revisions (
    run_id TEXT NOT NULL REFERENCES ai_runs(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES source_videos(id) ON DELETE CASCADE,
    command_id TEXT NOT NULL,
    actor TEXT NOT NULL CHECK (actor IN ('ai', 'user')),
    kind TEXT NOT NULL,
    base_editor_revision INTEGER NOT NULL,
    base_extraction_id TEXT,
    reason TEXT NOT NULL,
    evidence_ids TEXT NOT NULL,
    before_value TEXT NOT NULL,
    after_value TEXT NOT NULL,
    result TEXT NOT NULL,
    reverts_command_id TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY(run_id, command_id)
);

CREATE TABLE ai_speech_plans (
    source_id TEXT NOT NULL REFERENCES source_videos(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    editor_revision INTEGER NOT NULL,
    run_id TEXT NOT NULL REFERENCES ai_runs(id) ON DELETE CASCADE,
    utterances TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(source_id, revision)
);
