-- M3: frozen job inputs (the single job-input mechanism, R3), extraction<->job links,
-- sticky manual-edit provenance on segments (R30) and the model activation pointer.
ALTER TABLE jobs ADD COLUMN input_json TEXT NULL CHECK (input_json IS NULL OR json_valid(input_json));
ALTER TABLE extractions ADD COLUMN job_id TEXT NULL REFERENCES jobs(id);
ALTER TABLE segments ADD COLUMN user_edited_at TEXT NULL;
UPDATE segments SET user_edited_at=updated_at WHERE review_status IN ('edited','approved') OR deleted_at IS NOT NULL;
CREATE TABLE model_activations(
    model_id TEXT PRIMARY KEY,
    version TEXT NOT NULL,
    generation_rel_path TEXT NOT NULL,
    manifest_sha256 TEXT NOT NULL,
    installed_at TEXT NOT NULL,
    activated_by_attempt_id TEXT NOT NULL REFERENCES job_attempts(id),
    CHECK (installed_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'));
CREATE INDEX extractions_job_id ON extractions(job_id);
CREATE INDEX extractions_source ON extractions(source_video_id,created_at);
