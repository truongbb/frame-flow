-- M4 localization: provider settings, translation cache, the per-source voice-track pointer (R8),
-- fitting results on voice artifacts and execution checkpoints for translate/tts jobs (R30).
-- Job inputs stay in jobs.input_json (R3); there is no localization job-input table.
CREATE TABLE provider_settings(
    provider_id TEXT PRIMARY KEY CHECK (provider_id GLOB '[a-z0-9]*'),
    role TEXT NOT NULL CHECK (role IN ('translation','tts')),
    adapter TEXT NOT NULL,
    model TEXT,
    options_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(options_json)),
    updated_at TEXT NOT NULL,
    CHECK (updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'));
CREATE TABLE translation_cache(
    request_hash TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    translated_text TEXT NOT NULL,
    provider_request_id TEXT,
    artifact_id TEXT REFERENCES artifacts(id),
    created_at TEXT NOT NULL,
    PRIMARY KEY (request_hash, segment_id));
CREATE TABLE source_voice_tracks(
    source_video_id TEXT PRIMARY KEY REFERENCES source_videos(id),
    artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    stale INTEGER NOT NULL CHECK (stale IN (0,1)),
    updated_at TEXT NOT NULL);
ALTER TABLE voice_artifacts ADD COLUMN overflow_ms INTEGER NOT NULL DEFAULT 0 CHECK (overflow_ms >= 0);
ALTER TABLE voice_artifacts ADD COLUMN fit_json TEXT CHECK (fit_json IS NULL OR json_valid(fit_json));
CREATE INDEX artifacts_producer ON artifacts(project_id, producer_step, producer_config_hash, status);
CREATE INDEX voice_artifacts_keys ON voice_artifacts(segment_id, input_hash, config_hash);
CREATE TABLE localization_runs(
    job_id TEXT PRIMARY KEY REFERENCES jobs(id),
    resolved_json TEXT NOT NULL CHECK (json_valid(resolved_json)),
    resolved_hash TEXT NOT NULL,
    created_at TEXT NOT NULL);
CREATE TABLE localization_promotions(
    job_id TEXT NOT NULL REFERENCES jobs(id),
    result_key TEXT NOT NULL,
    outcome_json TEXT NOT NULL CHECK (json_valid(outcome_json)),
    promoted_at TEXT NOT NULL,
    PRIMARY KEY (job_id, result_key));
