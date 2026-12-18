CREATE TABLE ai_media_operations (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES ai_runs(id) ON DELETE CASCADE,
    command_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL,
    payload_json TEXT NOT NULL,
    result_json TEXT,
    UNIQUE(run_id, command_id)
);
CREATE TABLE ai_audio_candidates (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES ai_runs(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES source_videos(id) ON DELETE CASCADE,
    utterance_id TEXT NOT NULL,
    speech_revision INTEGER NOT NULL,
    editor_revision INTEGER NOT NULL,
    synthesis_hash TEXT NOT NULL,
    raw_artifact_id TEXT REFERENCES artifacts(id) ON DELETE SET NULL,
    fitted_artifact_id TEXT REFERENCES artifacts(id) ON DELETE SET NULL,
    status TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    fit_json TEXT NOT NULL,
    report_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX ai_audio_lookup ON ai_audio_candidates(run_id, utterance_id, speech_revision);
CREATE TABLE ai_voice_tracks (
    run_id TEXT PRIMARY KEY REFERENCES ai_runs(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES source_videos(id) ON DELETE CASCADE,
    editor_revision INTEGER NOT NULL,
    speech_revision INTEGER NOT NULL,
    artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    candidates_json TEXT NOT NULL,
    config_hash TEXT NOT NULL
);
CREATE TABLE ai_evidence (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES ai_runs(id) ON DELETE CASCADE,
    editor_revision INTEGER NOT NULL,
    speech_revision INTEGER NOT NULL,
    artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    subject_id TEXT,
    metadata_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE ai_quality_reports (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES ai_runs(id) ON DELETE CASCADE,
    editor_revision INTEGER NOT NULL,
    speech_revision INTEGER NOT NULL,
    kind TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    report_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX ai_quality_lookup ON ai_quality_reports(run_id, kind, editor_revision, speech_revision);
