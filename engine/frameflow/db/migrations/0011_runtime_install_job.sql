-- frameflow:foreign-keys-off
-- ML runtime install: jobs gain the project-less, source-less kind 'runtime_install'.
-- SQLite cannot alter a CHECK constraint, so jobs is rebuilt with the documented 12-step
-- procedure (foreign keys off, then foreign_key_check before commit), as in 0007.
CREATE TABLE jobs_v11(id TEXT PRIMARY KEY,project_id TEXT,source_video_id TEXT,kind TEXT NOT NULL,state TEXT NOT NULL,step TEXT NOT NULL,revision INTEGER NOT NULL,active_attempt_id TEXT,next_job_id TEXT,attempts INTEGER NOT NULL,max_attempts INTEGER NOT NULL,input_snapshot_hash TEXT NOT NULL,output_artifact_id TEXT,error_code TEXT,error_detail TEXT,queue_position INTEGER,created_at TEXT NOT NULL,started_at TEXT,finished_at TEXT,updated_at TEXT,input_json TEXT NULL CHECK (input_json IS NULL OR json_valid(input_json)),FOREIGN KEY(project_id) REFERENCES projects(id),
CHECK (kind IN ('download','proxy','separate','extract','translate','tts','render','preview_render','model_install','tool_update','cleanup','runtime_install')),
CHECK (state IN ('created','queued','running','waiting_review','completed','failed','cancelled')),
CHECK (revision>0),
CHECK (attempts>=0),
CHECK (max_attempts>0),
CHECK (queue_position IS NULL OR queue_position>0),
CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (started_at IS NULL OR started_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (finished_at IS NULL OR finished_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'),
CHECK (project_id IS NOT NULL OR kind IN ('tool_update','model_install','runtime_install')),
CHECK (source_video_id IS NOT NULL OR kind IN ('cleanup','tool_update','model_install','runtime_install')),
FOREIGN KEY(source_video_id) REFERENCES source_videos(id));
INSERT INTO jobs_v11(id,project_id,source_video_id,kind,state,step,revision,active_attempt_id,next_job_id,attempts,max_attempts,input_snapshot_hash,output_artifact_id,error_code,error_detail,queue_position,created_at,started_at,finished_at,updated_at,input_json)
SELECT id,project_id,source_video_id,kind,state,step,revision,active_attempt_id,next_job_id,attempts,max_attempts,input_snapshot_hash,output_artifact_id,error_code,error_detail,queue_position,created_at,started_at,finished_at,updated_at,input_json FROM jobs;
DROP TABLE jobs;
ALTER TABLE jobs_v11 RENAME TO jobs;
CREATE INDEX jobs_queue ON jobs(state,queue_position);
CREATE INDEX jobs_source ON jobs(source_video_id,created_at);
